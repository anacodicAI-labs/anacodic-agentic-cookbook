"""Character and word error rates against hand-corrected transcriptions.

Levenshtein distance is computed with a two-row DP table so a full page of
Hebrew (a few thousand characters) stays well under a millisecond and we
avoid a dependency for something this small.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# Hebrew letters that take a different form at the end of a word. OCR engines
# disagree about which form they emit, and the distinction never changes the
# reading, so both map to the same base letter before scoring.
_HEBREW_FINALS = {
    "ך": "כ",  # kaf
    "ם": "מ",  # mem
    "ן": "נ",  # nun
    "ף": "פ",  # pe
    "ץ": "צ",  # tsadi
}


def normalize(text: str, language: str = "und") -> str:
    """Fold away differences that are not transcription errors."""
    out = unicodedata.normalize("NFKC", text or "")
    # Hebrew vowel points and cantillation are rarely transcribed consistently.
    out = re.sub(r"[֑-ׇ]", "", out)
    if language == "he":
        out = "".join(_HEBREW_FINALS.get(ch, ch) for ch in out)
    out = re.sub(r"\s+", " ", out)
    return out.strip()


def levenshtein(a: list[str] | str, b: list[str] | str) -> int:
    if len(a) < len(b):
        a, b = b, a
    if not b:
        return len(a)

    previous = list(range(len(b) + 1))
    for i, item_a in enumerate(a, start=1):
        current = [i]
        for j, item_b in enumerate(b, start=1):
            current.append(min(
                previous[j] + 1,            # deletion
                current[j - 1] + 1,         # insertion
                previous[j - 1] + (item_a != item_b),  # substitution
            ))
        previous = current
    return previous[-1]


@dataclass
class ErrorRate:
    cer: float
    wer: float
    ref_chars: int
    ref_words: int
    edits_chars: int
    edits_words: int

    def as_dict(self) -> dict:
        return {
            "cer": round(self.cer, 4),
            "wer": round(self.wer, 4),
            "ref_chars": self.ref_chars,
            "ref_words": self.ref_words,
        }


def error_rate(reference: str, hypothesis: str, language: str = "und") -> ErrorRate:
    """CER/WER of `hypothesis` against `reference`, both normalized first.

    An empty reference yields a rate of 0.0 when the hypothesis is also empty
    and 1.0 otherwise, so blank gold pages never produce a division by zero.
    """
    ref = normalize(reference, language)
    hyp = normalize(hypothesis, language)

    ref_words = ref.split()
    hyp_words = hyp.split()

    char_edits = levenshtein(ref, hyp)
    word_edits = levenshtein(ref_words, hyp_words)

    cer = 0.0 if not ref else char_edits / len(ref)
    wer = 0.0 if not ref_words else word_edits / len(ref_words)
    if not ref and hyp:
        cer = 1.0
    if not ref_words and hyp_words:
        wer = 1.0

    return ErrorRate(
        cer=cer,
        wer=wer,
        ref_chars=len(ref),
        ref_words=len(ref_words),
        edits_chars=char_edits,
        edits_words=word_edits,
    )


def aggregate(rates: list[ErrorRate]) -> ErrorRate:
    """Corpus-level rate: total edits over total reference length.

    Averaging per-page rates would let a short page weigh as much as a dense
    one, so the totals are summed before dividing.
    """
    if not rates:
        return ErrorRate(0.0, 0.0, 0, 0, 0, 0)

    ref_chars = sum(r.ref_chars for r in rates)
    ref_words = sum(r.ref_words for r in rates)
    edits_chars = sum(r.edits_chars for r in rates)
    edits_words = sum(r.edits_words for r in rates)

    return ErrorRate(
        cer=edits_chars / ref_chars if ref_chars else 0.0,
        wer=edits_words / ref_words if ref_words else 0.0,
        ref_chars=ref_chars,
        ref_words=ref_words,
        edits_chars=edits_chars,
        edits_words=edits_words,
    )
