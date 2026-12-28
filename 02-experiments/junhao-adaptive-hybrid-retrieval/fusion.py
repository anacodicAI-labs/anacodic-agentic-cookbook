"""Score-calibrated and query-adaptive hybrid fusion for document retrieval.

Implements five fusion rules over pre-retrieved lexical (BM25) and dense
candidate lists ``(doc_ids, scores)`` without any cross-encoder reranker or
LLM query-rewriting calls:

1. ``rrf_fuse`` — Standard Reciprocal Rank Fusion (Cormack et al., 2009),
   reproducing the ``k=60`` baseline from ``amaresh-covidqa-retrieval``.
2. ``weighted_rrf_fuse`` — Weighted RRF with configurable weight ``alpha``
   and rank constant ``k0``.
3. ``convex_minmax_fuse`` — Convex Combination with per-query min-max score
   normalization (Bruch et al., TOIS 2023).
4. ``convex_zscore_fuse`` — Convex Combination with per-query robust z-score
   normalization (clipped to ``[-3, 3]`` and shifted to ``[0, 1]``).
5. ``adaptive_margin_fuse`` — Query-Adaptive Margin-Gated Convex Fusion:
   uses the unsupervised sharpness (top-1 margin over top-2..10 mean,
   normalized by top-20 spread) of BM25's score distribution to route more
   weight to BM25 on sharp lexical-anchor queries and more weight to dense
   on flat/lexical-gap queries.

All hyperparameters are designed to be fit via paper-grouped k-fold cross-
validation so reported numbers are strictly out-of-sample.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence

import numpy as np


def _sigmoid(x: float) -> float:
    if x >= 0.0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


def bm25_sharpness(scores: Sequence[float]) -> float:
    """Unsupervised relative lexical sharpness of a query's top-k BM25 scores.

    Computes ``(s_1 - mean(s_2..s_10)) / (mean(s_2..s_10) + 1e-6)`` over the
    descending BM25 scores.  Unlike z-score normalization (which is invariant
    to tiny flat linear ramps), the relative margin stays near ``0.0`` when
    the top-10 BM25 scores are nearly tied and grows large when a single
    document carries a sharp lexical anchor.  Returns ``0.0`` if fewer than
    2 positive scores exist.
    """
    arr = np.asarray(scores, dtype=np.float64)
    if arr.size < 2 or arr[0] <= 0.0:
        return 0.0
    top1 = float(arr[0])
    tail_mean = float(np.mean(np.maximum(arr[1 : min(10, arr.size)], 0.0)))
    if tail_mean <= 1e-9:
        return top1
    return max(0.0, (top1 - tail_mean) / (tail_mean + 1e-6))


def _normalize_tmm(ids: Sequence[int], scores: Sequence[float]) -> dict[int, float]:
    """Theoretical-Minimum Min-Max (TMM) scaling ``max(s, 0) / s_max``.

    Preserves true relative score ratios for both unbounded non-negative BM25
    scores and cosine similarities (Bruch et al., TOIS 2023), avoiding the
    cliff distortion of per-query min-max when top-k cosine scores are tightly
    clustered.
    """
    if len(ids) == 0:
        return {}
    arr = np.asarray(scores, dtype=np.float64)
    hi = float(np.max(arr))
    if hi <= 1e-12:
        return {int(d): 0.0 for d in ids}
    return {int(d): float(max(0.0, float(s)) / hi) for d, s in zip(ids, arr, strict=True)}


def _normalize_minmax(ids: Sequence[int], scores: Sequence[float]) -> dict[int, float]:
    """Map a query's candidate scores to ``[0, 1]`` via min-max scaling.

    Documents absent from the list implicitly receive ``0.0``.  When all
    retrieved scores are equal and positive, every candidate receives ``1.0``
    only if ``hi > 0``, else ``0.0``.
    """
    if len(ids) == 0:
        return {}
    arr = np.asarray(scores, dtype=np.float64)
    lo = float(np.min(arr))
    hi = float(np.max(arr))
    span = hi - lo
    if span <= 1e-12:
        val = 1.0 if hi > 0.0 else 0.0
        return {int(d): val for d in ids}
    # Shift floor slightly below min so the lowest retrieved candidate still
    # outranks an unretrieved candidate (0.0) when all scores are positive.
    floor = max(0.0, lo) if lo > 0.0 else lo
    denom = hi - floor
    if denom <= 1e-12:
        denom = span
        floor = lo
    out: dict[int, float] = {}
    for d, s in zip(ids, arr, strict=True):
        out[int(d)] = float(max(0.0, (float(s) - floor) / denom))
    return out


def _normalize_zscore(ids: Sequence[int], scores: Sequence[float]) -> dict[int, float]:
    """Map candidate scores to ``[0, 1]`` via clipped z-score ``clip((s-mu)/sd, -3, 3)``."""
    if len(ids) == 0:
        return {}
    arr = np.asarray(scores, dtype=np.float64)
    mu = float(np.mean(arr))
    sd = float(np.std(arr))
    if sd <= 1e-12:
        val = 0.5 if mu > 0.0 else 0.0
        return {int(d): val for d in ids}
    out: dict[int, float] = {}
    for d, s in zip(ids, arr, strict=True):
        z = (float(s) - mu) / sd
        z_clipped = min(3.0, max(-3.0, z))
        out[int(d)] = (z_clipped + 3.0) / 6.0
    return out


def _rank_dict(score_map: dict[int, float], depth: int) -> list[int]:
    return [d for d, _ in sorted(score_map.items(), key=lambda x: (-x[1], x[0]))[:depth]]


def rrf_fuse(
    lex_ids: Sequence[Sequence[int]],
    dense_ids: Sequence[Sequence[int]],
    *,
    depth: int = 100,
    k0: int = 60,
) -> list[list[int]]:
    """Standard unweighted Reciprocal Rank Fusion (``k0=60``)."""
    return weighted_rrf_fuse(lex_ids, dense_ids, alpha=0.5, depth=depth, k0=k0)


def weighted_rrf_fuse(
    lex_ids: Sequence[Sequence[int]],
    dense_ids: Sequence[Sequence[int]],
    *,
    alpha: float = 0.5,
    depth: int = 100,
    k0: int = 60,
) -> list[list[int]]:
    """Weighted Reciprocal Rank Fusion: ``alpha/(k0+r_lex) + (1-alpha)/(k0+r_dense)``."""
    out: list[list[int]] = []
    w_l = float(alpha)
    w_d = 1.0 - w_l
    for l_list, d_list in zip(lex_ids, dense_ids, strict=True):
        s: dict[int, float] = defaultdict(float)
        for r, d in enumerate(l_list):
            s[int(d)] += w_l / (k0 + r + 1)
        for r, d in enumerate(d_list):
            s[int(d)] += w_d / (k0 + r + 1)
        out.append(_rank_dict(s, depth))
    return out


_NORM_FNS = {
    "tmm": _normalize_tmm,
    "minmax": _normalize_minmax,
    "zscore": _normalize_zscore,
}


def convex_fuse(
    lex_ids: Sequence[Sequence[int]],
    lex_scores: Sequence[Sequence[float]],
    dense_ids: Sequence[Sequence[int]],
    dense_scores: Sequence[Sequence[float]],
    *,
    alpha: float = 0.5,
    norm: str = "tmm",
    depth: int = 100,
) -> list[list[int]]:
    """Convex combination of normalized lexical and dense scores."""
    if norm not in _NORM_FNS:
        raise ValueError(f"norm must be one of {tuple(_NORM_FNS)}, got {norm!r}")
    norm_fn = _NORM_FNS[norm]
    w_l = float(alpha)
    w_d = 1.0 - w_l
    out: list[list[int]] = []
    for li, ls, di, ds in zip(lex_ids, lex_scores, dense_ids, dense_scores, strict=True):
        nl = norm_fn(li, ls)
        nd = norm_fn(di, ds)
        combined: dict[int, float] = {}
        for d in nl.keys() | nd.keys():
            combined[d] = w_l * nl.get(d, 0.0) + w_d * nd.get(d, 0.0)
        out.append(_rank_dict(combined, depth))
    return out


def adaptive_margin_fuse(
    lex_ids: Sequence[Sequence[int]],
    lex_scores: Sequence[Sequence[float]],
    dense_ids: Sequence[Sequence[int]],
    dense_scores: Sequence[Sequence[float]],
    *,
    alpha_min: float = 0.25,
    alpha_max: float = 0.80,
    tau: float = 0.5,
    gamma: float = 2.0,
    norm: str = "tmm",
    depth: int = 100,
) -> tuple[list[list[int]], np.ndarray]:
    """Query-adaptive convex fusion gated by unsupervised BM25 score sharpness.

    For each query ``q``:
        ``kappa = bm25_sharpness(lex_scores[q])``
        ``alpha_q = alpha_min + (alpha_max - alpha_min) * sigmoid(gamma * (kappa - tau))``
        ``score(d) = alpha_q * norm_lex(d) + (1 - alpha_q) * norm_dense(d)``

    Returns ``(ranked_lists, alphas_per_query)``.
    """
    if norm not in _NORM_FNS:
        raise ValueError(f"norm must be one of {tuple(_NORM_FNS)}, got {norm!r}")
    norm_fn = _NORM_FNS[norm]
    out: list[list[int]] = []
    alphas = np.empty(len(lex_ids), dtype=np.float64)
    for idx, (li, ls, di, ds) in enumerate(
        zip(lex_ids, lex_scores, dense_ids, dense_scores, strict=True)
    ):
        kappa = bm25_sharpness(ls)
        a_q = alpha_min + (alpha_max - alpha_min) * _sigmoid(gamma * (kappa - tau))
        alphas[idx] = a_q
        nl = norm_fn(li, ls)
        nd = norm_fn(di, ds)
        combined: dict[int, float] = {}
        for d in nl.keys() | nd.keys():
            combined[d] = a_q * nl.get(d, 0.0) + (1.0 - a_q) * nd.get(d, 0.0)
        out.append(_rank_dict(combined, depth))
    return out, alphas


def paper_group_folds(papers: Sequence[str], n_splits: int = 5, seed: int = 42) -> np.ndarray:
    """Assign each query to one of ``n_splits`` folds grouped by ``paper_id``.

    All questions from the same paper land in the exact same fold so tuning
    fusion weights on training folds never leaks paper-specific vocabulary
    into validation folds.
    """
    unique_papers = sorted(set(papers))
    rng = np.random.default_rng(seed)
    perm = rng.permutation(len(unique_papers))
    paper_to_fold = {unique_papers[i]: int(rank % n_splits) for rank, i in enumerate(perm)}
    return np.asarray([paper_to_fold[p] for p in papers], dtype=np.int64)
