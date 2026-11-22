"""One reader for every upload.

Text and Word files are parsed. A PDF or a photo is classified per page:

  digital  → Docling (text layer only). PyMuPDF if Docling is absent.
  scan     → RapidOCR, then a vision model if that read is empty or unsure.
  mixed    → the printed layer stays; only the ink outside it is read onward.

A vision call transcribes. It does not run for a page that already has text,
and a missing vision key does not replace the page with an error sentence.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import threading
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)

# A page is digital when it has a real text layer and images do not cover it.
# These are ratios of the page rectangle, not a character count of the whole file.
DIGITAL_WORDS = 25
DIGITAL_TEXT_RATIO = 0.12
DIGITAL_MAX_IMAGE_RATIO = 0.45
MIXED_WORDS = 8
MIXED_IMAGE_RATIO = 0.22
OCR_CONFIDENCE_MIN = 0.55
INK_RATIO_MIN = 0.0015

ZIP_MAX_FILES = 30
ZIP_MAX_MEMBER_BYTES = 20 * 1024 * 1024
ZIP_MAX_TOTAL_BYTES = 50 * 1024 * 1024

_WATERMARK = frozenset({
    "page", "pages", "copyright", "confidential", "draft", "printed", "watermark", "of",
})

_CODE_SUFFIXES = frozenset({
    ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".c", ".cpp", ".h", ".hpp",
    ".cs", ".r", ".sql", ".sh", ".bash", ".css", ".go", ".rs", ".php", ".rb",
    ".kt", ".json", ".yaml", ".yml", ".xml",
})
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".tiff", ".tif", ".bmp", ".webp"})
_TEXT_SUFFIXES = frozenset({".txt", ".md", ".markdown", ".csv", ".tsv", ".html", ".htm"}) | _CODE_SUFFIXES

_native_lock = threading.Lock()
_rapidocr_engine: Any = None
_rapidocr_failed = False

DoclingPages = Callable[[bytes, str], dict[int, str] | None]
OcrImage = Callable[[bytes], tuple[str, float] | None]
VisionImage = Callable[..., str]


def supported_extensions() -> set[str]:
    from .submission_text_extract import TEXT_SUBMISSION_SUFFIXES

    return set(_TEXT_SUFFIXES) | set(_IMAGE_SUFFIXES) | set(TEXT_SUBMISSION_SUFFIXES) | {".pdf", ".zip"}


def is_binary_document(filename: str) -> bool:
    """A PDF, a photo, or a zip. Everything else is already text or Word."""
    return Path(filename).suffix.lower() in _IMAGE_SUFFIXES | {".pdf", ".zip"}


def meaningful_words(text: str) -> list[str]:
    """Letter-words, with a page-number or copyright line counting as none."""
    words = [w for w in re.findall(r"[^\W\d_]+", text or "", flags=re.UNICODE) if len(w) >= 2]
    if words and all(w.lower() in _WATERMARK for w in words):
        return []
    return words


def classify_page(
    *,
    words: int,
    text_ratio: float,
    image_ratio: float,
    has_images: bool,
) -> str:
    """digital, scan, mixed, or blank."""
    if words <= 0 and not has_images and image_ratio < 0.02:
        return "blank"
    if words > 0 and not has_images and image_ratio < 0.05:
        return "digital"
    if (
        words >= DIGITAL_WORDS
        and text_ratio >= DIGITAL_TEXT_RATIO
        and image_ratio < DIGITAL_MAX_IMAGE_RATIO
    ):
        return "digital"
    if words >= MIXED_WORDS and image_ratio >= MIXED_IMAGE_RATIO:
        return "mixed"
    if words < MIXED_WORDS and (has_images or image_ratio >= 0.1):
        return "scan"
    if words >= MIXED_WORDS:
        return "digital"
    return "blank"


def pdf_is_born_digital(data: bytes) -> bool:
    """True when the file has a text layer and no page is only a picture.

    A mixed page (printed text plus a figure) still belongs in the Docling
    chunker. A scanned page does not: the chunker has OCR off, so that file
    takes the RapidOCR / vision ladder instead. A file that cannot be opened
    returns True so the chunker still gets its try.
    """
    try:
        kinds = _pdf_kinds(data)
    except Exception:  # noqa: BLE001 — an unreadable file is the chunker's problem
        log.warning("pdf classification failed", exc_info=True)
        return True
    if not kinds:
        return True
    return "scan" not in kinds and any(k in ("digital", "mixed") for k in kinds)


def pages_to_text(pages: list[dict]) -> str:
    return "\n\n".join(str(p.get("text") or "").strip() for p in pages if str(p.get("text") or "").strip())


def extract_upload_sync(
    data: bytes,
    filename: str,
    lang: str = "auto",
    *,
    docling_pages: DoclingPages | None = None,
    ocr_image: OcrImage | None = None,
    vision_image: VisionImage | None = None,
    zip_depth: int = 0,
) -> list[dict]:
    SUPPORTED_LANGUAGES = {"hindi", "punjabi", "english", "sanskrit", "auto"}  # copied from terrier-ta claude_ocr_service

    if lang not in SUPPORTED_LANGUAGES:
        raise ValueError(
            f"Unsupported language '{lang}'. Supported: {', '.join(sorted(SUPPORTED_LANGUAGES))}"
        )
    name = Path(filename).name or filename
    suffix = Path(name).suffix.lower()
    if suffix not in supported_extensions():
        raise ValueError(
            f"Unsupported file type '{suffix or '(none)'}' for {name!r}. "
            f"Supported: {', '.join(sorted(supported_extensions()))}."
        )
    docling = docling_pages if docling_pages is not None else _default_docling
    ocr = ocr_image if ocr_image is not None else _default_ocr
    vision = vision_image if vision_image is not None else _default_vision

    if suffix == ".zip":
        return _extract_zip(data, name, lang, docling, ocr, vision, zip_depth)
    if suffix == ".pdf":
        return _extract_pdf(data, name, lang, docling, ocr, vision)
    if suffix in _IMAGE_SUFFIXES:
        return [_extract_image(data, name, lang, ocr, vision)]
    return [_page(1, _read_text_document(name, data), "text", name, lang)]


async def extract_upload(data: bytes, filename: str, lang: str = "auto") -> list[dict]:
    return await asyncio.to_thread(extract_upload_sync, data, filename, lang)


def _page(number: int, text: str, extractor: str, filename: str, lang: str) -> dict:
    return {
        "page": number,
        "text": text or "",
        "language": lang,
        "source_file": filename,
        "figures": [],
        "extractor": extractor,
    }


def _read_text_document(filename: str, data: bytes) -> str:
    from .submission_text_extract import extract_submission_text, is_text_submission

    suffix = Path(filename).suffix.lower()
    if is_text_submission(filename):
        return extract_submission_text(filename, data)
    if suffix in (".html", ".htm"):
        return _html_to_text(data)
    if b"\x00" in data[:4096]:
        raise ValueError(f"{filename} is not a text file.")
    return data.decode("utf-8", errors="replace")


class _HTMLText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip = True

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = False
        if tag in ("p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def _html_to_text(data: bytes) -> str:
    parser = _HTMLText()
    parser.feed(data.decode("utf-8", errors="replace"))
    return re.sub(r"\n{3,}", "\n\n", "".join(parser.parts)).strip()


def _extract_zip(data, filename, lang, docling, ocr, vision, zip_depth: int) -> list[dict]:
    if zip_depth > 0:
        raise ValueError(f"Nested zip archives are not accepted ({filename}).")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError(f"{filename} is not a zip archive.") from exc
    members = [
        info for info in archive.infolist()
        if not info.is_dir()
        and not info.filename.startswith("__MACOSX")
        and not Path(info.filename).name.startswith(".")
    ]
    if len(members) > ZIP_MAX_FILES:
        raise ValueError(f"{filename} has {len(members)} files; the limit is {ZIP_MAX_FILES}.")
    total = 0
    pages: list[dict] = []
    page_no = 1
    for info in members:
        if info.file_size > ZIP_MAX_MEMBER_BYTES:
            raise ValueError(f"{info.filename} is larger than {ZIP_MAX_MEMBER_BYTES // (1024 * 1024)} MB.")
        total += info.file_size
        if total > ZIP_MAX_TOTAL_BYTES:
            raise ValueError(f"{filename} unpacks to more than {ZIP_MAX_TOTAL_BYTES // (1024 * 1024)} MB.")
        member_name = Path(info.filename).name
        sub = extract_upload_sync(
            archive.read(info),
            member_name,
            lang,
            docling_pages=docling,
            ocr_image=ocr,
            vision_image=vision,
            zip_depth=zip_depth + 1,
        )
        for item in sub:
            copied = dict(item)
            copied["page"] = page_no
            copied["source_file"] = f"{filename}/{info.filename}"
            pages.append(copied)
            page_no += 1
    if not pages:
        raise ValueError(f"{filename} contains no files.")
    return pages


def _pdf_kinds(data: bytes) -> list[str]:
    import fitz

    doc = fitz.open(stream=data, filetype="pdf")
    try:
        return [_signals(page)["kind"] for page in doc]
    finally:
        doc.close()


def _signals(page: Any) -> dict[str, Any]:
    import fitz

    raw = page.get_text("text") or ""
    words = meaningful_words(raw)
    page_area = max(float(page.rect.width * page.rect.height), 1.0)
    text_area = 0.0
    try:
        blocks = page.get_text("dict").get("blocks") or []
    except Exception:  # noqa: BLE001
        blocks = []
    for block in blocks:
        if block.get("type") != 0 or not block.get("bbox"):
            continue
        rect = fitz.Rect(block["bbox"])
        text_area += abs(rect.width * rect.height)
    image_ratio, has_images = _image_ratio(page, page_area)
    kind = classify_page(
        words=len(words),
        text_ratio=min(text_area / page_area, 1.0),
        image_ratio=image_ratio,
        has_images=has_images,
    )
    return {"text": raw, "kind": kind}


def _image_ratio(page: Any, page_area: float) -> tuple[float, bool]:
    import fitz

    images = page.get_images() or []
    has_images = bool(images)
    area = 0.0
    try:
        infos = page.get_image_info() or []
    except Exception:  # noqa: BLE001
        infos = []
    for info in infos:
        bbox = info.get("bbox") if isinstance(info, dict) else None
        if not bbox:
            continue
        rect = fitz.Rect(bbox)
        area += abs(rect.width * rect.height)
    if area <= 0 and has_images:
        area = page_area
    return min(area / page_area, 1.0), has_images


def _extract_pdf(data, filename, lang, docling, ocr, vision) -> list[dict]:
    import fitz

    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:  # noqa: BLE001 — a bad PDF is a rejected upload, not a server error
        raise ValueError(f"Could not read {filename}.") from exc
    try:
        signals = [_signals(page) for page in doc]
        docling_text: dict[int, str] = {}
        if any(s["kind"] in ("digital", "mixed") for s in signals):
            parsed = docling(data, filename)
            if parsed:
                docling_text = parsed
        pages: list[dict] = []
        for index, signal in enumerate(signals):
            kind = signal["kind"]
            printed, printed_by = _printed_text(docling_text.get(index + 1, ""), signal["text"])
            if kind == "blank":
                pages.append(_page(index + 1, "", "blank", filename, lang))
                continue
            if kind == "digital":
                pages.append(_page(index + 1, printed, printed_by or "pymupdf", filename, lang))
                continue
            ink_png, ink_ratio = _render_page(doc, index, mask_text=(kind == "mixed"))
            if ink_ratio < INK_RATIO_MIN:
                pages.append(_page(index + 1, printed, printed_by or "blank", filename, lang))
                continue
            ocr_text, confidence = _read_ocr(ocr, ink_png)
            if _ocr_accepted(ocr_text, confidence, kind):
                pages.append(_page(
                    index + 1,
                    _combine(printed, ocr_text, kind),
                    "mixed" if kind == "mixed" else "ocr",
                    filename,
                    lang,
                ))
                continue
            ink = _read_vision(vision, ink_png, handwriting_only=(kind == "mixed"), language=lang, printed=printed)
            if ink is None:
                pages.append(_page(index + 1, printed, printed_by or "pymupdf", filename, lang))
                continue
            pages.append(_page(
                index + 1,
                _combine(printed, ink, kind),
                "mixed" if kind == "mixed" and printed else "vision",
                filename,
                lang,
            ))
        return pages
    finally:
        doc.close()


def _printed_text(docling_text: str, pymupdf_text: str) -> tuple[str, str]:
    docling_text = (docling_text or "").strip()
    pymupdf_text = (pymupdf_text or "").strip()
    if len(meaningful_words(docling_text)) >= len(meaningful_words(pymupdf_text)) and docling_text:
        return docling_text, "docling"
    if pymupdf_text:
        return pymupdf_text, "pymupdf"
    return docling_text, "docling" if docling_text else ""


def _ocr_accepted(text: str, confidence: float, kind: str) -> bool:
    if confidence < OCR_CONFIDENCE_MIN or not (text or "").strip():
        return False
    if kind == "mixed":
        return True
    return len(meaningful_words(text)) >= 5 or len(text.strip()) >= 20


def _combine(printed: str, ink: str, kind: str) -> str:
    printed = (printed or "").strip()
    ink = (ink or "").strip()
    if kind == "mixed" and printed and ink:
        return f"{printed}\n\n[handwritten]\n{ink}"
    return printed or ink


def _read_ocr(ocr: OcrImage, png: bytes) -> tuple[str, float]:
    try:
        result = ocr(png)
    except Exception:  # noqa: BLE001 — a failed engine is an empty read, not a crashed upload
        log.warning("classical ocr failed", exc_info=True)
        return "", 0.0
    if not result:
        return "", 0.0
    text, confidence = result
    return text or "", float(confidence or 0.0)


def _read_vision(
    vision: VisionImage,
    png: bytes,
    *,
    handwriting_only: bool,
    language: str,
    printed: str,
) -> str | None:
    """The ink transcript, or None when no vision backend exists and printed text is enough."""
    try:
        return vision(png, handwriting_only=handwriting_only, language=language)
    except RuntimeError:
        if printed.strip():
            log.warning("vision backend unavailable; keeping the printed layer")
            return None
        raise


def _render_page(doc: Any, index: int, *, mask_text: bool) -> tuple[bytes, float]:
    import fitz

    single = fitz.open()
    try:
        single.insert_pdf(doc, from_page=index, to_page=index)
        page = single[0]
        if mask_text:
            try:
                blocks = page.get_text("dict").get("blocks") or []
            except Exception:  # noqa: BLE001
                blocks = []
            redacted = False
            for block in blocks:
                if block.get("type") == 0 and block.get("bbox"):
                    page.add_redact_annot(fitz.Rect(block["bbox"]), fill=(1, 1, 1))
                    redacted = True
            if redacted:
                page.apply_redactions()
        matrix = fitz.Matrix(2.0, 2.0)
        pix = page.get_pixmap(matrix=matrix, alpha=False)
        try:
            png = pix.tobytes(output="png")
        except TypeError:
            png = pix.tobytes("png")
        return png, _ink_ratio(png)
    finally:
        single.close()


def _ink_ratio(png: bytes) -> float:
    from PIL import Image

    image = Image.open(io.BytesIO(png)).convert("L")
    pixels = image.tobytes()
    if not pixels:
        return 0.0
    sample = pixels[::8]
    dark = sum(1 for value in sample if value < 240)
    return dark / len(sample)


def _extract_image(data: bytes, filename: str, lang: str, ocr: OcrImage, vision: VisionImage) -> dict:
    try:
        ratio = _ink_ratio(data)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Could not read {filename}.") from exc
    if ratio < INK_RATIO_MIN:
        return _page(1, "", "blank", filename, lang)
    ocr_text, confidence = _read_ocr(ocr, data)
    if _ocr_accepted(ocr_text, confidence, "scan"):
        return _page(1, ocr_text, "ocr", filename, lang)
    text = _read_vision(vision, data, handwriting_only=False, language=lang, printed="")
    return _page(1, text or "", "vision", filename, lang)


def _default_docling(data: bytes, filename: str) -> dict[int, str] | None:
    try:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption
    except ImportError:
        return None
    import os
    import tempfile

    suffix = Path(filename).suffix or ".pdf"
    handle = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    handle.write(data)
    handle.close()
    try:
        opts = PdfPipelineOptions()
        opts.do_ocr = False
        opts.do_table_structure = True
        converter = DocumentConverter(
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)}
        )
        with _native_lock:
            result = converter.convert(handle.name)
        return _pages_from_docling(result.document)
    except Exception:  # noqa: BLE001 — PyMuPDF text is the fallback for this page
        log.warning("docling parse failed for %s", filename, exc_info=True)
        return None
    finally:
        try:
            os.unlink(handle.name)
        except OSError:
            pass


def _pages_from_docling(document: Any) -> dict[int, str]:
    buckets: dict[int, list[str]] = {}
    iterator = getattr(document, "iterate_items", None)
    if not callable(iterator):
        markdown = document.export_to_markdown() or ""
        return {1: markdown} if markdown.strip() else {}
    for item, _level in iterator():
        label = str(getattr(item, "label", "") or "").lower()
        text = ""
        if "table" in label:
            exporter = getattr(item, "export_to_markdown", None)
            if callable(exporter):
                try:
                    text = exporter() or ""
                except Exception:  # noqa: BLE001
                    text = ""
        elif any(part in label for part in ("text", "header", "title", "list", "caption", "paragraph", "formula")):
            text = getattr(item, "text", "") or ""
        else:
            continue
        if not str(text).strip():
            continue
        provs = getattr(item, "prov", None) or []
        page_no = 1
        if provs:
            page_no = int(getattr(provs[0], "page_no", 1) or 1)
        buckets.setdefault(page_no, []).append(str(text).strip())
    return {page: "\n\n".join(parts) for page, parts in buckets.items()}


def _default_ocr(png: bytes) -> tuple[str, float] | None:
    engine = _rapidocr()
    if engine is None:
        return None
    from PIL import Image

    import numpy as np

    image = np.array(Image.open(io.BytesIO(png)).convert("RGB"))
    with _native_lock:
        raw = engine(image)
    texts, scores = _rapidocr_lines(raw)
    if not texts:
        return "", 0.0
    confidence = sum(scores) / len(scores) if scores else 0.0
    return "\n".join(texts), confidence


def _rapidocr() -> Any:
    global _rapidocr_engine, _rapidocr_failed
    if _rapidocr_engine is not None or _rapidocr_failed:
        return _rapidocr_engine
    with _native_lock:
        if _rapidocr_engine is not None or _rapidocr_failed:
            return _rapidocr_engine
        for module_name in ("rapidocr_onnxruntime", "rapidocr"):
            try:
                module = __import__(module_name, fromlist=["RapidOCR"])
                _rapidocr_engine = module.RapidOCR()
                return _rapidocr_engine
            except Exception:  # noqa: BLE001 — the engine is optional; vision is the next step
                continue
        _rapidocr_failed = True
        return None


def _rapidocr_lines(raw: Any) -> tuple[list[str], list[float]]:
    if isinstance(raw, tuple):
        raw = raw[0]
    if hasattr(raw, "txts"):
        texts = [str(t) for t in (raw.txts or []) if str(t).strip()]
        scores = [float(s) for s in (raw.scores or [])]
        return texts, scores
    if not raw:
        return [], []
    texts: list[str] = []
    scores: list[float] = []
    for item in raw:
        if isinstance(item, (list, tuple)) and len(item) >= 3:
            texts.append(str(item[1]))
            scores.append(float(item[2]))
    return texts, scores


def _default_vision(png: bytes, *, handwriting_only: bool, language: str) -> str:
    # In terrier-ta this calls claude_ocr_service.transcribe_image (a paid vision API).
    # Here no vision model runs unless a notebook passes vision_image=... explicitly,
    # so tests never spend money by accident. See ocr_lib/vision.py.
    return ""
