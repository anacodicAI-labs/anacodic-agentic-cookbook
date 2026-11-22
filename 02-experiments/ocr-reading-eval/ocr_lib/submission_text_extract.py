"""Read a student submission that is not a scanned image, as text, without OCR.

OCR exists for one thing: pixels with no text layer. A `.py`, `.ipynb`, `.csv`, `.md` or
`.docx` submission already carries its own text — running it through vision OCR would be
slower, cost a vision-model call for nothing, and require a vision provider to be
configured for a submission that never needed one. `run_submission_code`
(`code_sandbox.py`) already executes a `.py`/`.ipynb` found in a submission folder; this
is what lets the *file itself* reach that folder in the first place, alongside the text a
grading prompt reads.
"""

from __future__ import annotations

from pathlib import Path

#: Everything here is read directly as text; claude_ocr_service.SUPPORTED_EXTENSIONS
#: (the scanned-image formats) is the other half of "what a submission can be".
TEXT_SUBMISSION_SUFFIXES = (".py", ".md", ".markdown", ".csv", ".ipynb", ".docx", ".txt")


def is_text_submission(filename: str) -> bool:
    return Path(filename).suffix.lower() in TEXT_SUBMISSION_SUFFIXES


def extract_submission_text(filename: str, data: bytes) -> str:
    """The readable text of one submitted file, however it is encoded on disk."""
    suffix = Path(filename).suffix.lower()
    if suffix == ".docx":
        return _extract_docx(data)
    if suffix == ".ipynb":
        return _extract_notebook(data)
    return data.decode("utf-8", errors="replace")


def _extract_docx(data: bytes) -> str:
    import io

    from docx import Document

    doc = Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def _extract_notebook(data: bytes) -> str:
    import nbformat

    try:
        nb = nbformat.reads(data.decode("utf-8", errors="replace"), as_version=4)
    except Exception:  # noqa: BLE001 — a notebook that won't parse still grades on its raw text
        return data.decode("utf-8", errors="replace")

    parts: list[str] = []
    for i, cell in enumerate(nb.cells, start=1):
        kind = cell.get("cell_type", "code")
        source = (cell.get("source") or "").strip()
        if not source:
            continue
        parts.append(f"[Cell {i} — {kind}]\n{source}")
        if kind == "code":
            for out in cell.get("outputs") or []:
                text = out.get("text") or (out.get("data") or {}).get("text/plain")
                if not text:
                    continue
                out_text = "".join(text) if isinstance(text, list) else str(text)
                if out_text.strip():
                    parts.append(f"[Output]\n{out_text.strip()}")
    return "\n\n".join(parts)
