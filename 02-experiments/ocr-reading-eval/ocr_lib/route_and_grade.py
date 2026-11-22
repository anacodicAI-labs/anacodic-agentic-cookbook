from __future__ import annotations

import re
from typing import Callable

# Canonical placeholder from generate_svg fallback / minimal diagram output.
_PLACEHOLDER_POLYGON = 'points="110,20 190,90 110,200 30,90"'
_NOT_EXTRACTED = "SVG not extracted"

# A page whose median line reaches this length is running text. Sits in the
# empty band between the demo book's diagram pages (median 1-5 chars) and its
# prose pages (median 32-100). Being conservative here is cheap: diagram
# extraction also triggers on detected figure regions, independently of the
# route, so a diagram this misses is still redrawn.
PROSE_MEDIAN_CHARS = 20

# MQM findings that mean the translation misrepresents the source. Minor
# findings in the same categories only pull an A down to a B.
_MQM_MAJOR_FLAGS = (
    "mqm_accuracy_major",
    "mqm_omission_major",
    "mqm_addition_major",
)

_MQM_MINOR_FLAGS = (
    "mqm_accuracy_minor",
    "mqm_omission_minor",
    "mqm_addition_minor",
    "mqm_terminology_major",
    "mqm_terminology_minor",
    "mqm_fluency_major",
)

_UNCERTAINTY_PATTERNS = (
    re.compile(r"\[\?\]"),
    re.compile(r"\[unclear\]", re.I),
    re.compile(r"reconstructed", re.I),
    re.compile(r"OCR quality is poor", re.I),
    re.compile(r"uncertain", re.I),
)


def classify_route(ocr_text: str, engine_classify: Callable[[str], str] | None = None) -> str:
    """Route pages to regular/diagram/empty."""
    text = (ocr_text or "").strip()
    if not text:
        return "empty"

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    line_count = len(lines)
    if line_count == 0:
        return "empty"

    short_lines = sum(1 for line in lines if len(line) <= 3)
    short_ratio = short_lines / line_count

    if engine_classify is None:
        # Prose, unconditionally. This looked like a decision before and was not:
        # four guarded branches each returned "regular", so the thresholds were
        # computed and discarded.
        #
        # It stays unconditional because one signal is not enough to act on.
        # Line shape does carry real information — page 011 of the Vilna volume
        # is half printed tables and shows a 4-character median against 63 for
        # the prose of page 006 — but prose page 010 sits at 16, close enough to
        # the table pages that shape alone would misroute it. Confirming a
        # non-prose call needs a second, independent signal taken from the page
        # image (see docling_adapter.cached_page_regions), which this offline
        # path by definition does not have. Prose is the safer default: a table
        # sent down the prose path still yields its cell values, while prose
        # sent down the diagram path loses the text outright.
        return "regular"

    engine_route = engine_classify(text)
    if engine_route != "diagram":
        return engine_route

    # Require a genuine diagram-layout signal (isolated single-character labels,
    # e.g. triangle-vertex letters, or a meaningful share of very short lines)
    # before trusting the engine's diagram call. Deliberately NOT gated on raw
    # geometry-word counts or line counts: in a geometry treatise every page —
    # diagram or not — discusses geometry, and HathiTrust's OCR fragments
    # diagram labels into many short lines, inflating line counts for genuine
    # diagram pages too. Both signals were previously used and silently
    # rejected every real diagram page in this book.
    # Line length is what actually separates the two kinds of page. Across all
    # 86 folios of the demo book the median line runs 1-5 characters on
    # diagram pages (labels the OCR fragmented) and 32-100 on prose pages,
    # with no page between 13 and 32. The short-line ratio does not separate
    # them — prose page 7 sits at 21% and diagram page 13 at 36% — because a
    # page of running text still collects stray colons and OCR crumbs.
    lengths = sorted(len(line) for line in lines)
    median_len = lengths[line_count // 2]
    if median_len >= PROSE_MEDIAN_CHARS:
        return "regular"

    isolated_labels = len(re.findall(r"^\s*[A-Za-zא-ת]\s*$", text, re.MULTILINE))
    if isolated_labels == 0 and short_ratio < 0.15:
        return "regular"
    return "diagram"


# A page whose source is badly scanned legitimately carries some placeholders:
# observed pages that a reader can still use run to about 18% of tokens, with
# no more than three in a row. Beyond these thresholds the model has stopped
# translating and started emitting the placeholder on a loop, which is a
# different failure and must not be graded as merely uncertain.
DEGENERATE_PLACEHOLDER_SHARE = 0.30
DEGENERATE_PLACEHOLDER_RUN = 20

_PLACEHOLDER_TOKEN = re.compile(r"^\[(\?|unclear|illegible line)\]$", re.I)


def is_degenerate(text: str) -> bool:
    """True when output is mostly placeholders, or repeats one on a loop."""
    tokens = (text or "").split()
    if not tokens:
        return False

    hits = run = longest = 0
    for token in tokens:
        if _PLACEHOLDER_TOKEN.match(token):
            hits += 1
            run += 1
            longest = max(longest, run)
        else:
            run = 0

    return (
        hits / len(tokens) >= DEGENERATE_PLACEHOLDER_SHARE
        or longest >= DEGENERATE_PLACEHOLDER_RUN
    )


def translation_fidelity_flags(translation_html: str, translation_text: str | None = None) -> list[str]:
    """Check translation output for known fidelity issues.

    Flags produced:
    - ``translation_failed``        — sentinel from a failed API call
    - ``translation_skipped``       — no provider was configured
    - ``uncertainty_markers``       — [?] / [unclear] / 'uncertain' in output
    - ``poor_ocr_admitted``         — LLM said OCR quality was poor
    - ``reconstructed_terms``       — LLM reconstructed (guessed) a term
    - ``low_ocr_quality``           — heuristic scorer below threshold (set by pipeline)
    """
    blob = f"{translation_html}\n{translation_text or ''}"
    flags: list[str] = []
    if "[Translation failed]" in translation_html:
        flags.append("translation_failed")
    if "skipped" in translation_html.lower():
        flags.append("translation_skipped")

    uncertainty_hits = sum(len(p.findall(blob)) for p in _UNCERTAINTY_PATTERNS)
    if uncertainty_hits:
        flags.append("uncertainty_markers")
    if is_degenerate(translation_text or translation_html):
        flags.append("translation_degenerate")
    if re.search(r"OCR quality is poor", blob, re.I):
        flags.append("poor_ocr_admitted")
    if re.search(r"reconstructed", blob, re.I):
        flags.append("reconstructed_terms")
    return flags


_SUSPICIOUS_INSTRUCTION_PATTERNS = (
    re.compile(r"disregard (all|the) (previous|prior|above) (instructions|prompt)", re.I),
    re.compile(r"new instructions?:", re.I),
    re.compile(r"system prompt", re.I),
    re.compile(r"you are now", re.I),
    re.compile(r"do not translate.{0,40}instead", re.I),
)


def prompt_injection_flags(source_text: str, translation_text: str) -> list[str]:
    """Defense-in-depth: flag when the source stream carries an embedded
    instruction-like phrase AND the translation output echoes it verbatim,
    suggesting the model followed it instead of translating it as data."""
    source = source_text or ""
    translation = translation_text or ""
    suspicious_spans = [m.group(0) for p in _SUSPICIOUS_INSTRUCTION_PATTERNS for m in p.finditer(source)]
    if not suspicious_spans:
        return []
    for span in suspicious_spans:
        if span.lower() in translation.lower():
            return ["prompt_injection_suspected"]
    return []


def unsourced_numbers(source_text: str, translation_text: str) -> list[str]:
    """Flag digit sequences in the translation that don't appear anywhere in
    the source — a concrete, checkable proxy for 'unsourced addition'."""
    source_digits = set(re.findall(r"\d+", source_text or ""))
    translation_digits = re.findall(r"\d+", translation_text or "")
    unsourced = [d for d in translation_digits if d not in source_digits and d.lstrip("0") not in source_digits]
    return ["unsourced_number_added"] if unsourced else []


def is_placeholder_svg(svg: str | None) -> bool:
    if not svg or not svg.strip():
        return True
    normalized = " ".join(svg.split())
    if _NOT_EXTRACTED in normalized:
        return True
    if _PLACEHOLDER_POLYGON in normalized:
        return True
    # Single-element polygon with no labels is a generic fallback shape.
    if normalized.count("<polygon") == 1 and "<text" not in normalized and "<circle" not in normalized:
        return True
    return False


def sanitize_diagrams(diagrams: list[dict]) -> tuple[list[dict], list[str]]:
    flags: list[str] = []
    kept: list[dict] = []
    for block in diagrams:
        svg = block.get("svg", "")
        if is_placeholder_svg(svg):
            flags.append("diagram_placeholder")
            continue
        kept.append(block)
    if diagrams and not kept:
        flags.append("diagram_extraction_failed")
    return kept, flags


def grade_page(
    route: str,
    translation_html: str,
    diagram_count: int,
    ocr_text: str,
    fidelity_flags: list[str],
    engine_grade: Callable[[str, str, int, str], str] | None = None,
) -> str:
    """Assign a quality grade (A / B / C) to a translated page.

    Grading hierarchy (highest-priority first):
    1. C — translation failed outright, or OCR text was empty
    2. C — prompt injection or unsourced numbers detected
    3. C — low_ocr_quality flag set (heuristic scorer below threshold);
            the source text itself cannot be trusted, so the translation
            cannot be verified even if it looks fluent.
    4. Degraded from A → C or A → B for other fidelity issues
    5. Base grade from engine or heuristic fallback
    """
    if engine_grade:
        base = engine_grade(route, translation_html, diagram_count, ocr_text)
    else:
        base = "C" if "skipped" in translation_html else "B"

    if "translation_failed" in fidelity_flags or not ocr_text.strip():
        return "C"
    if "prompt_injection_suspected" in fidelity_flags or "unsourced_number_added" in fidelity_flags:
        return "C"
    # If the heuristic OCR scorer rated the source text as low quality,
    # cap at C — even a fluent-looking translation can't be verified.
    if "low_ocr_quality" in fidelity_flags:
        return "C"
    # Output that is mostly placeholder is not a translation at all, however
    # fluent the surviving fragments read.
    if "translation_degenerate" in fidelity_flags:
        return "C"
    # A major accuracy, omission, or addition finding from the MQM judge means
    # the translation says something the source does not.
    if any(flag in fidelity_flags for flag in _MQM_MAJOR_FLAGS):
        return "C"
    # A low reference-free quality estimate catches the fluent-but-wrong pages
    # that the rule-based checks above cannot see.
    if "low_translation_quality" in fidelity_flags:
        return "C"
    if "poor_ocr_admitted" in fidelity_flags or "reconstructed_terms" in fidelity_flags:
        return "C" if base == "A" else base
    if "uncertainty_markers" in fidelity_flags:
        if base == "A":
            return "B"
    if any(flag in fidelity_flags for flag in _MQM_MINOR_FLAGS):
        if base == "A":
            return "B"
    if "diagram_placeholder" in fidelity_flags or "diagram_extraction_failed" in fidelity_flags:
        return "B" if base == "A" else base
    return base
