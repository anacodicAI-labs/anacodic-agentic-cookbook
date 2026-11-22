"""Compare two independent readings of a page and report where they agree.

Two recognisers that fail in different ways rarely invent the same wrong line, so
agreement between them is evidence and disagreement is a question. With only two
readings there is no majority to settle a dispute — this module therefore sorts
rather than corrects. Deciding a contested line needs a third reading or a human.

The lines do not correspond one to one: the bundled HathiTrust text and Kraken
disagree about where lines begin, and on a bad page by how many there are. They
are aligned first, by the same edit-distance reasoning used on characters, with
whole lines as the symbols.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from . import metrics

log = logging.getLogger(__name__)

# Two readings of one printed line are rarely identical on this material, so
# "agreed" cannot mean "equal". A quarter of the characters differing is about
# where a reader stops recognising the two as the same line.
AGREEMENT_THRESHOLD = 0.75
# Below this, two lines are not the same line of print at all and should be left
# unpaired rather than aligned to each other.
PAIRING_FLOOR = 0.40

AGREED = "agreed"
DISPUTED = "disputed"
ONLY_A = "only_a"
ONLY_B = "only_b"


@dataclass
class LinePair:
    a: str | None
    b: str | None
    similarity: float
    status: str

    @property
    def text(self) -> str:
        """The reading to show. A disputed line has no agreed reading."""
        return (self.a if self.a is not None else self.b) or ""


@dataclass
class PageConsensus:
    pairs: list[LinePair] = field(default_factory=list)

    @property
    def agreed(self) -> int:
        return sum(1 for p in self.pairs if p.status == AGREED)

    @property
    def disputed(self) -> int:
        return sum(1 for p in self.pairs if p.status == DISPUTED)

    @property
    def unmatched(self) -> int:
        return sum(1 for p in self.pairs if p.status in (ONLY_A, ONLY_B))

    @property
    def score(self) -> float:
        """Share of lines both readings agree on. 0.0 when there are none."""
        return self.agreed / len(self.pairs) if self.pairs else 0.0


def similarity(a: str, b: str, language: str = "und") -> float:
    """1.0 for identical lines, 0.0 for entirely different ones."""
    if not (a or "").strip() and not (b or "").strip():
        return 1.0
    if not (a or "").strip() or not (b or "").strip():
        return 0.0
    cer = metrics.error_rate(a, b, language).cer
    return max(0.0, 1.0 - cer)


def align(
    a_lines: list[str], b_lines: list[str], language: str = "und"
) -> list[LinePair]:
    """Pair up two readings of the same page, allowing for missing lines.

    Needleman-Wunsch over lines: a pairing scores its similarity, and leaving a
    line unpaired costs a fixed amount, so the alignment prefers to skip a line
    the other reading missed rather than force it onto an unrelated neighbour.
    """
    gap = -PAIRING_FLOOR
    n, m = len(a_lines), len(b_lines)

    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        best[i][0] = best[i - 1][0] + gap
    for j in range(1, m + 1):
        best[0][j] = best[0][j - 1] + gap

    scores = [[similarity(a, b, language) for b in b_lines] for a in a_lines]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            best[i][j] = max(
                best[i - 1][j - 1] + scores[i - 1][j - 1],
                best[i - 1][j] + gap,
                best[i][j - 1] + gap,
            )

    pairs: list[LinePair] = []
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and best[i][j] == best[i - 1][j - 1] + scores[i - 1][j - 1]:
            sim = scores[i - 1][j - 1]
            if sim >= PAIRING_FLOOR:
                pairs.append(LinePair(
                    a_lines[i - 1], b_lines[j - 1], sim,
                    AGREED if sim >= AGREEMENT_THRESHOLD else DISPUTED,
                ))
            else:
                # Aligned by position but not the same line of print.
                pairs.append(LinePair(a_lines[i - 1], None, 0.0, ONLY_A))
                pairs.append(LinePair(None, b_lines[j - 1], 0.0, ONLY_B))
            i, j = i - 1, j - 1
        elif i > 0 and best[i][j] == best[i - 1][j] + gap:
            pairs.append(LinePair(a_lines[i - 1], None, 0.0, ONLY_A))
            i -= 1
        else:
            pairs.append(LinePair(None, b_lines[j - 1], 0.0, ONLY_B))
            j -= 1

    pairs.reverse()
    return pairs


def compare(a_text: str, b_text: str, language: str = "und") -> PageConsensus:
    """Compare two whole-page readings."""
    a_lines = [l.strip() for l in (a_text or "").splitlines() if l.strip()]
    b_lines = [l.strip() for l in (b_text or "").splitlines() if l.strip()]
    return PageConsensus(pairs=align(a_lines, b_lines, language))
