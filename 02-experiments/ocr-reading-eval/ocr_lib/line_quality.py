"""Per-line legibility scoring, so a partly-readable page yields a partly
usable translation instead of nothing.

Damage is rarely spread evenly over a page. On the demo book the small-type
geometry lines are corrupt while the headings and colophon in larger type are
clean — the scanner simply could not resolve the smaller face. Sending the
whole page as one blob forces the translator to either mark everything
uncertain or invent text to bridge the gaps.

Scoring each line lets the good ones through and replaces the rest with an
explicit marker, which the translator cannot confabulate from.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .ocr_cleaner import score_ocr_quality

ILLEGIBLE_MARKER = "[illegible line]"

# Hebrew letters that take a distinct form at the end of a word.
HEBREW_FINALS = "םןךףץ"
# Letters that cannot legally end a Hebrew word — kaf, nun, pe and tsadi must
# take their final form there — plus samekh, which is legal but is what this
# book's corruption substitutes for final mem. Vav is deliberately absent: it
# has no final form and ends words constantly ("his", "their").
HEBREW_CONFUSED_ENDINGS = "סכנפצ"

_HEBREW_WORD_RE = re.compile(r"[֐-׿]+")
_HEBREW_RANGE_RE = re.compile(r"[֐-׿]")

# Scripts whose word endings carry the orthographic signal below.
_FINAL_FORM_LANGUAGES = ("he", "yi")


@dataclass
class LineScore:
    index: int
    text: str
    score: float
    legible: bool

    @property
    def marker_or_text(self) -> str:
        return self.text if self.legible else ILLEGIBLE_MARKER


def _hebrew_score(line: str) -> float | None:
    """Legibility from Hebrew word endings, or None if the line has too
    little Hebrew to judge.

    Real Hebrew words ending in mem, nun, kaf, pe or tsadi must use the final
    form. The corruption substitutes samekh, producing words that end in a
    letter that cannot legally end a word. A line dominated by such endings
    is not Hebrew any more.
    """
    words = [w for w in _HEBREW_WORD_RE.findall(line) if len(w) > 1]
    if len(words) < 3:
        return None

    finals = sum(1 for w in words if w[-1] in HEBREW_FINALS)
    suspect = sum(1 for w in words if w[-1] in HEBREW_CONFUSED_ENDINGS)

    if finals + suspect == 0:
        # No word ends in either an expected final form or a confusable
        # letter — nothing to conclude from this signal.
        return None

    # Proportion of "ending-bearing" words that used a legal final form.
    return finals / (finals + suspect)


def score_line(line: str, language: str = "und") -> float:
    """Legibility of one line, 0.0 (garbage) to 1.0 (clean)."""
    text = line.strip()
    if not text:
        return 0.0

    if language in _FINAL_FORM_LANGUAGES and _HEBREW_RANGE_RE.search(text):
        hebrew = _hebrew_score(text)
        if hebrew is not None:
            return round(hebrew, 3)

    # Fall back to the page-level character heuristics, which work on any
    # script but are weaker on a single short line.
    return score_ocr_quality(text, text, language).score


def score_lines(text: str, language: str = "und", threshold: float = 0.35) -> list[LineScore]:
    scores: list[LineScore] = []
    for index, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        value = score_line(line, language)
        scores.append(LineScore(index=index, text=line, score=value, legible=value >= threshold))
    return scores


def redact_illegible(
    text: str, language: str = "und", threshold: float = 0.35
) -> tuple[str, list[LineScore]]:
    """Replace unreadable lines with a marker, keeping the readable ones.

    A threshold of 0 disables the feature and returns the text unchanged,
    which is the pre-existing behaviour.
    """
    if threshold <= 0:
        return text, []

    scores = score_lines(text, language, threshold)
    if not scores:
        return text, []

    # Consecutive illegible lines collapse to a single marker: a run of five
    # unreadable lines is one gap to a reader, not five.
    out: list[str] = []
    previous_dropped = False
    for line in scores:
        if line.legible:
            out.append(line.text)
            previous_dropped = False
        else:
            if not previous_dropped:
                out.append(ILLEGIBLE_MARKER)
            previous_dropped = True

    return "\n".join(out), scores


def dropped(scores: list[LineScore]) -> list[int]:
    return [line.index for line in scores if not line.legible]


def mostly_illegible(scores: list[LineScore]) -> bool:
    """True when more than half the page could not be read."""
    if not scores:
        return False
    return len(dropped(scores)) > len(scores) / 2
