"""Deterministic unit tests for score-calibrated and adaptive hybrid fusion."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from fusion import (  # noqa: E402
    adaptive_margin_fuse,
    bm25_sharpness,
    convex_fuse,
    paper_group_folds,
    rrf_fuse,
    weighted_rrf_fuse,
)


def test_bm25_sharpness_distinguishes_peaked_vs_flat() -> None:
    peaked = [25.0, 4.0, 3.8, 3.7, 3.5, 3.4, 3.3, 3.2, 3.1, 3.0]
    flat = [4.2, 4.1, 4.0, 3.9, 3.8, 3.7, 3.6, 3.5, 3.4, 3.3]
    assert bm25_sharpness(peaked) > bm25_sharpness(flat) + 1.0
    assert bm25_sharpness([0.0, 0.0, 0.0]) == 0.0
    assert bm25_sharpness([5.0]) == 0.0


def test_rrf_matches_weighted_rrf_at_half() -> None:
    lex = [[10, 20, 30], [5, 6, 7]]
    dense = [[20, 40, 10], [7, 8, 5]]
    assert rrf_fuse(lex, dense, depth=5, k0=60) == weighted_rrf_fuse(
        lex, dense, alpha=0.5, depth=5, k0=60
    )


def test_convex_fuse_preserves_sharp_rank1_anchor_where_rrf_loses() -> None:
    """Construct the exact COVID-QA failure mode: BM25 has a massive rank-1
    exact-match lead (score 30 vs 5), dense puts a decoy at rank 1 and the
    gold doc at rank 4.  Unweighted RRF flips the decoy above gold; convex
    score combination preserves the gold doc at rank 1."""
    lex_ids = [[1, 2, 3, 4]]
    lex_scores = [[30.0, 5.0, 4.8, 4.5]]
    dense_ids = [[2, 5, 6, 1]]
    dense_scores = [[0.82, 0.80, 0.79, 0.78]]

    # RRF: doc 2 gets 1/62 + 1/61 > doc 1 (1/61 + 1/64) -> flips decoy 2 to rank 1!
    rrf_ranked = rrf_fuse(lex_ids, dense_ids, depth=4, k0=60)[0]
    assert rrf_ranked[0] == 2

    # Convex TMM (theoretical-min max-norm) with alpha=0.5 keeps gold doc 1 at rank 1!
    cc_ranked = convex_fuse(
        lex_ids, lex_scores, dense_ids, dense_scores, alpha=0.5, norm="tmm", depth=4
    )[0]
    assert cc_ranked[0] == 1


def test_adaptive_margin_fuse_routes_peaked_to_bm25_and_flat_to_dense() -> None:
    lex_ids = [
        [1, 2, 3, 4, 5],  # query 0: sharp BM25 peak on doc 1
        [10, 11, 12, 13, 14],  # query 1: flat BM25 scores (lexical gap)
    ]
    lex_scores = [
        [28.0, 3.0, 2.9, 2.8, 2.7],
        [4.05, 4.02, 4.00, 3.98, 3.95],
    ]
    dense_ids = [
        [2, 3, 4, 5, 1],
        [99, 10, 11, 12, 13],  # dense strongly identifies doc 99 on lexical-gap query
    ]
    dense_scores = [
        [0.80, 0.78, 0.76, 0.74, 0.72],
        [0.92, 0.50, 0.49, 0.48, 0.47],
    ]

    ranked, alphas = adaptive_margin_fuse(
        lex_ids,
        lex_scores,
        dense_ids,
        dense_scores,
        alpha_min=0.20,
        alpha_max=0.85,
        tau=0.8,
        gamma=2.5,
        norm="tmm",
        depth=5,
    )
    assert alphas[0] > 0.70, f"expected high lexical weight on peaked query, got {alphas[0]}"
    assert alphas[1] < 0.35, f"expected low lexical weight on flat query, got {alphas[1]}"
    assert ranked[0][0] == 1
    assert ranked[1][0] == 99


def test_paper_group_folds_has_zero_paper_overlap() -> None:
    papers = [f"p{i % 20}" for i in range(100)]
    folds = paper_group_folds(papers, n_splits=5, seed=42)
    assert set(folds.tolist()) == {0, 1, 2, 3, 4}
    seen_by_fold = {f: set() for f in range(5)}
    for p, f in zip(papers, folds, strict=True):
        seen_by_fold[int(f)].add(p)
    for f1 in range(5):
        for f2 in range(f1 + 1, 5):
            assert seen_by_fold[f1].isdisjoint(seen_by_fold[f2])


@pytest.mark.parametrize("norm", ["invalid"])
def test_invalid_norm_raises(norm: str) -> None:
    with pytest.raises(ValueError, match="norm must be"):
        convex_fuse([[1]], [[1.0]], [[1]], [[1.0]], norm=norm)
    with pytest.raises(ValueError, match="norm must be"):
        adaptive_margin_fuse([[1]], [[1.0]], [[1]], [[1.0]], norm=norm)
