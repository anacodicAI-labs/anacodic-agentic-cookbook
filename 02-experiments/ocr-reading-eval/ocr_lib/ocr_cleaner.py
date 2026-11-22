"""
ocr_cleaner.py -- Pre-LLM OCR text normalisation and quality scoring.

Ported and extended from v2/src/llm_translation/agents/extractor.py.
Runs BEFORE text is sent to any translation provider, reducing noise tokens
and catching garbage pages before wasting API budget.
"""
from __future__ import annotations

import re
from typing import NamedTuple

# ---------------------------------------------------------------------------
# Character-level OCR replacement tables
# ---------------------------------------------------------------------------

# Common fixes for LTR historical scripts (Latin / Italian / Renaissance print)
_OCR_REPLACEMENTS_LTR: list[tuple[str, str]] = [
    # Long-s -> modern s (pre-1800 print)
    ("\u017f", "s"),
    # Common ligature artefacts
    ("\ufb01", "fi"),
    ("\ufb02", "fl"),
    ("\ufb00", "ff"),
    ("\ufb03", "ffi"),
    ("\ufb04", "ffl"),
    ("\ufb06", "st"),
    ("\ufb05", "st"),
    # Dashes / hyphens
    ("\u2013", "\u2014"),
    ("\u2010", "-"),
    # Quotation marks -> straight ASCII
    ("\u201c", '"'),
    ("\u201d", '"'),
    ("\u2018", "'"),
    ("\u2019", "'"),
]

# Hebrew-specific OCR normalisation
_OCR_REPLACEMENTS_HE: list[tuple[str, str]] = [
    ("\u201c", '"'),
    ("\u201d", '"'),
    ("\u2018", "'"),
    ("\u2019", "'"),
    ("\u2013", "\u2014"),
    ("\u2010", "-"),
    ("\u05f4", '"'),  # Hebrew gershayim
    ("\u05f3", "'"),  # Hebrew geresh
]

# ---------------------------------------------------------------------------
# Regex patterns
# ---------------------------------------------------------------------------

_HYPHEN_LINEBREAK_RE = re.compile(r"(\w)-\s*\n\s*(\w)")
_RUNNING_HEADER_RE = re.compile(r"^\s*[A-Z\s]{5,40}\s*$", re.MULTILINE)
_PAGE_NUMBER_RE = re.compile(r"^\s*\d{1,4}\s*$", re.MULTILINE)
_STRAY_ASCII_IN_HEBREW_RE = re.compile(
    r"(?<=[\u0590-\u05FF])\s*[A-Za-z]\s*(?=[\u0590-\u05FF])"
)
_GARBAGE_RE = re.compile(
    r"[^\w\s.,;:!?\'\"()\-\u2014\[\]&@#%/\\\u00C0-\u024F\u0590-\u05FF]+",
    re.IGNORECASE,
)

# Word-length norms per language: (min_good, max_good, min_ok, max_ok)
_WORD_LEN_NORMS: dict[str, tuple[float, float, float, float]] = {
    "la": (4.0, 9.0, 2.5, 12.0),
    "it": (3.5, 8.0, 2.5, 11.0),
    "he": (2.5, 6.0, 1.5, 9.0),
    "und": (3.0, 9.0, 2.0, 12.0),
}


class OcrQualityResult(NamedTuple):
    score: float
    flagged: bool
    notes: str | None


def clean_ocr_text(text: str, language: str = "und") -> str:
    """Normalise raw OCR text before sending to a translation LLM."""
    if not text:
        return text

    is_rtl = language in ("he", "ar", "fa", "yi")
    replacements = _OCR_REPLACEMENTS_HE if is_rtl else _OCR_REPLACEMENTS_LTR
    for old, new in replacements:
        text = text.replace(old, new)

    if not is_rtl:
        text = _HYPHEN_LINEBREAK_RE.sub(r"\1\2", text)

    lines = text.split("\n")
    cleaned_lines: list[str] = []
    for i, line in enumerate(lines):
        if not is_rtl and i < 2 and _RUNNING_HEADER_RE.match(line):
            continue
        if _PAGE_NUMBER_RE.match(line):
            continue
        cleaned_lines.append(line)
    text = "\n".join(cleaned_lines)

    if is_rtl:
        text = _STRAY_ASCII_IN_HEBREW_RE.sub(" ", text)

    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def score_ocr_quality(cleaned: str, raw: str, language: str = "und") -> OcrQualityResult:
    """Heuristic quality score for OCR text (0.0=garbage, 1.0=clean). No LLM used."""
    text = cleaned.strip()
    if not text:
        return OcrQualityResult(0.0, True, "Empty page after cleaning")

    scores: list[float] = []
    lang = language if language in _WORD_LEN_NORMS else "und"
    min_good, max_good, min_ok, max_ok = _WORD_LEN_NORMS[lang]

    total_chars = len(text)
    alpha_chars = sum(1 for c in text if c.isalpha())
    if total_chars > 0:
        scores.append(min(alpha_chars / total_chars / 0.68, 1.0))
    else:
        scores.append(0.0)

    words = text.split()
    if words:
        avg_len = sum(len(w) for w in words) / len(words)
        if min_good <= avg_len <= max_good:
            scores.append(1.0)
        elif min_ok <= avg_len <= max_ok:
            scores.append(0.65)
        else:
            scores.append(0.2)
    else:
        scores.append(0.0)

    garbage_matches = _GARBAGE_RE.findall(text)
    garbage_chars = sum(len(m) for m in garbage_matches)
    if total_chars > 0:
        scores.append(max(1.0 - (garbage_chars / total_chars * 12.0), 0.0))
    else:
        scores.append(0.0)

    content_lines = [line for line in text.split("\n") if line.strip()]
    if len(content_lines) > 3:
        lengths = [len(line) for line in content_lines]
        avg_line = sum(lengths) / len(lengths)
        if avg_line > 0:
            variance = sum((l - avg_line) ** 2 for l in lengths) / len(lengths)
            cov = (variance ** 0.5) / avg_line
            scores.append(max(1.0 - cov, 0.0))

    final_score = round(sum(scores) / len(scores), 3) if scores else 0.0

    notes: str | None = None
    if final_score < 0.4:
        notes = f"Very low OCR quality ({final_score:.2f}). Likely unreadable."
    elif final_score < 0.6:
        notes = f"Low OCR quality ({final_score:.2f}). Translation may be unreliable."

    return OcrQualityResult(score=final_score, flagged=False, notes=notes)


def clean_and_score(text: str, language: str = "und") -> tuple[str, float]:
    """Convenience: clean and score in one call.

    Returns
    -------
    tuple[str, float]
        (cleaned_text, quality_score).  The score is in [0.0, 1.0].
    """
    cleaned = clean_ocr_text(text, language)
    result = score_ocr_quality(cleaned, text, language)
    return cleaned, result.score
