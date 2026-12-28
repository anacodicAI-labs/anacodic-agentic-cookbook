"""Reproducible COVID-QA score-calibrated & adaptive hybrid retrieval benchmark.

Evaluates on ``anacodicai-labs/covidqa-bench`` (1,840 scorable questions;
5,949 chunks in ``questions_only`` and 64,965 chunks in ``full_with_decoys``):

1. Reproduces the exact baselines from ``amaresh-covidqa-retrieval``:
   - BM25 (``bm25s``, English stopwords): 0.5808 / 0.4663 nDCG@10
   - BGE small v1.5: 0.4268 / 0.3480 nDCG@10
   - Unweighted RRF (k=60): 0.5437 / 0.4591 nDCG@10
2. Evaluates apples-to-apples fusion upgrades on the EXACT same BM25 + BGE-small
   candidate pools (depth=100, zero extra embedding cost, zero reranker):
   - Weighted RRF (out-of-fold tuned alpha & k0)
   - Convex MinMax Combination (out-of-fold tuned alpha)
   - Convex Z-Score Combination (out-of-fold tuned alpha)
   - Adaptive Margin-Gated Convex Fusion (out-of-fold tuned gate over BM25 sharpness)
3. Evaluates lexical stemming (BM25 + Porter stemmer) + a stronger lightweight
   dense embedder (``BAAI/bge-base-en-v1.5`` and ``Alibaba-NLP/gte-modernbert-base``)
   fused with score-calibrated & adaptive fusion.
4. All tuned fusion parameters are selected strictly inside 5-fold
   paper-grouped cross-validation (``GroupKFold`` by ``paper_id``), so every
   reported number is 100% out-of-sample.

Outputs committed CSVs and summary JSON under ``results/`` (all < 5 MB).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import sys
import time
import unicodedata
from pathlib import Path

import bm25s
import faiss
import numpy as np
import pandas as pd
import Stemmer
from huggingface_hub import hf_hub_download

HERE = Path(__file__).resolve().parent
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

HF_REPO = "anacodicai-labs/covidqa-bench"
KS = (1, 3, 5, 10, 20)
TOPK = 100
DISC = 1.0 / np.log2(np.arange(2, TOPK + 2))

CONTEXT_RE = re.compile(
    "|".join(
        [
            r"\bthis (study|report|review|paper|article|research|analysis|trial|survey|work|letter|editorial|commentary|case|investigation|experiment|project|protocol|manuscript|publication|passage|text|document)\b",
            r"\b(the|our) (present|current) (study|work|analysis)\b",
            r"\bthe (authors|researchers|investigators|passage|text|document)\b",
            r"\bthese (authors|researchers|investigators|studies|results|findings)\b",
            r"\b(in|from|of) (this|the) (study|paper|report|review|article|passage)\b",
            r"^(is there|are there) (a |any )?(treatment|vaccine|cure|therapy)s?\??$",
            r"^what (did|do) (they|the authors) ",
            r"\bpassage\s?[ab]\b",
            r"\baccording to (the )?passage",
        ]
    ),
    re.IGNORECASE,
)

EMBEDDERS = {
    "bge_small": {
        "name": "BGE small v1.5",
        "model": "BAAI/bge-small-en-v1.5",
        "query_prefix": "Represent this sentence for searching relevant passages: ",
        "doc_prefix": "",
        "batch": 128,
        "max_len": 512,
    },
    "bge_base": {
        "name": "BGE base v1.5",
        "model": "BAAI/bge-base-en-v1.5",
        "query_prefix": "Represent this sentence for searching relevant passages: ",
        "doc_prefix": "",
        "batch": 96,
        "max_len": 512,
    },
    "gte_modernbert": {
        "name": "GTE ModernBERT base",
        "model": "Alibaba-NLP/gte-modernbert-base",
        "query_prefix": "",
        "doc_prefix": "",
        "batch": 64,
        "max_len": 512,
    },
}


def file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()[:16]


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s)).lower()
    s = re.sub(r"(\w)-\s+(\w)", r"\1\2", s)
    return re.sub(r"\s+", " ", s).strip()


def load_corpus():
    q_path = Path(hf_hub_download(HF_REPO, "gold/questions.jsonl", repo_type="dataset"))
    c_path = Path(hf_hub_download(HF_REPO, "chunks.jsonl", repo_type="dataset"))
    with open(c_path, encoding="utf-8") as f:
        raw_c = [json.loads(line) for line in f if line.strip()]
    with open(q_path, encoding="utf-8") as f:
        raw_q = [json.loads(line) for line in f if line.strip()]

    chunks = pd.DataFrame(
        {
            "chunk_id": [str(c["chunk_id"]) for c in raw_c],
            "paper": [str(c["chunk_id"]).split(":")[0] for c in raw_c],
            "text": [c.get("text") or "" for c in raw_c],
            "index_text": [c.get("embed_text") or c.get("text") or "" for c in raw_c],
        }
    )
    id_set = set(chunks["chunk_id"])
    id_to_row = {cid: i for i, cid in enumerate(chunks["chunk_id"])}

    q_rows = []
    for q in raw_q:
        gold = [g for g in (q.get("gold_chunk_ids") or []) if g in id_set]
        if not gold:
            continue
        q_rows.append(
            {
                "qid": str(q["id"]),
                "paper": str(q["paper_id"]),
                "question": str(q["question"]),
                "gold_rows": [id_to_row[g] for g in gold],
                "context_dependent": bool(CONTEXT_RE.search(str(q["question"]).strip())),
            }
        )
    qdf = pd.DataFrame(q_rows)
    q_papers = {q["paper_id"] for q in raw_q}
    setting_rows = {
        "questions_only": np.where(chunks["paper"].isin(q_papers))[0],
        "full_with_decoys": np.arange(len(chunks)),
    }

    # Compute stem-based lexical overlap between each question and its gold chunk(s)
    stemmer = Stemmer.Stemmer("english")
    stop = set(bm25s.stopwords.STOPWORDS_EN) | {
        "study",
        "studies",
        "patient",
        "patients",
        "found",
        "use",
        "used",
        "using",
        "also",
        "may",
        "one",
        "two",
    }

    def stems(t: str) -> set[str]:
        toks = [w for w in re.findall(r"[a-z0-9]+", norm_text(t)) if w not in stop and len(w) > 2]
        return set(stemmer.stemWords(toks))

    overlaps = []
    for _, row in qdf.iterrows():
        qs = stems(row["question"])
        if not qs:
            overlaps.append(1.0)
            continue
        ps: set[str] = set()
        for r in row["gold_rows"]:
            ps |= stems(chunks["text"].iat[r])
        overlaps.append(len(qs & ps) / len(qs))
    qdf["lexical_overlap"] = overlaps

    hashes = {"questions": file_sha(q_path), "chunks": file_sha(c_path)}
    return chunks, qdf, setting_rows, hashes


def score_ranking(ranked_rows: list[list[int]], gold_rows_list: list[list[int]]) -> dict[str, np.ndarray]:
    n = len(ranked_rows)
    out = {f"{m}@{k}": np.zeros(n, dtype=np.float64) for k in KS for m in ("hit", "recall", "mrr", "ndcg")}
    for i, (ranked, gold) in enumerate(zip(ranked_rows, gold_rows_list, strict=True)):
        rel = set(gold)
        n_rel = len(rel)
        top = ranked[:TOPK]
        flags = np.fromiter((d in rel for d in top), dtype=np.float64, count=len(top))
        hit_pos = np.flatnonzero(flags)
        first = int(hit_pos[0]) + 1 if hit_pos.size else None
        for k in KS:
            f = flags[:k]
            h = float(f.sum())
            out[f"hit@{k}"][i] = float(h > 0)
            out[f"recall@{k}"][i] = h / n_rel
            out[f"mrr@{k}"][i] = 1.0 / first if first is not None and first <= k else 0.0
            idcg = float(DISC[: min(k, n_rel)].sum())
            out[f"ndcg@{k}"][i] = float((f * DISC[: len(f)]).sum() / idcg)
    return out


def boot_ci(values: np.ndarray, iters: int = 2000, seed: int = 42) -> tuple[float, float]:
    rs = np.random.RandomState(seed)
    means = values[rs.randint(0, len(values), size=(iters, len(values)))].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return float(lo), float(hi)


def paired_boot(a: np.ndarray, b: np.ndarray, iters: int = 2000, seed: int = 42):
    d = a - b
    lo, hi = boot_ci(d, iters=iters, seed=seed)
    return float(d.mean()), lo, hi, int((d > 0).sum()), int((d < 0).sum()), bool(lo > 0 or hi < 0)


def run_bm25(texts: list[str], row_ids: np.ndarray, queries: list[str], *, stemmed: bool, method: str = "lucene"):
    stemmer = Stemmer.Stemmer("english") if stemmed else None
    t0 = time.perf_counter()
    corpus_tok = bm25s.tokenize(texts, stopwords="en", stemmer=stemmer, show_progress=False)
    model = bm25s.BM25(method=method)
    model.index(corpus_tok, show_progress=False)
    index_s = time.perf_counter() - t0

    t1 = time.perf_counter()
    q_tok = bm25s.tokenize(queries, stopwords="en", stemmer=stemmer, show_progress=False)
    idx, scores = model.retrieve(q_tok, k=min(TOPK, len(row_ids)), show_progress=False)
    search_s = time.perf_counter() - t1

    ids_out = [row_ids[r].tolist() for r in np.asarray(idx)]
    scores_out = [np.asarray(s, dtype=np.float64).tolist() for s in np.asarray(scores)]
    return ids_out, scores_out, index_s, search_s


def encode_dense(key: str, texts: list[str], queries: list[str], cache_dir: Path, device: str):
    cfg = EMBEDDERS[key]
    cache_dir.mkdir(parents=True, exist_ok=True)
    doc_path = cache_dir / f"{key}_docs.npy"
    q_path = cache_dir / f"{key}_queries.npy"
    if doc_path.exists() and q_path.exists():
        d_emb = np.load(doc_path)
        q_emb = np.load(q_path)
        if len(d_emb) == len(texts) and len(q_emb) == len(queries):
            return d_emb, q_emb, 0.0

    from sentence_transformers import SentenceTransformer
    import torch

    if device == "auto":
        device = "mps" if torch.backends.mps.is_available() else "cpu"

    t0 = time.perf_counter()
    model = SentenceTransformer(cfg["model"], device=device)
    model.max_seq_length = cfg["max_len"]
    q_inputs = [cfg["query_prefix"] + q for q in queries]
    d_inputs = [cfg["doc_prefix"] + d for d in texts]
    q_emb = model.encode(
        q_inputs,
        batch_size=cfg["batch"],
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    ).astype("float32")
    d_emb = model.encode(
        d_inputs,
        batch_size=cfg["batch"],
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=True,
    ).astype("float32")
    enc_s = time.perf_counter() - t0
    np.save(doc_path, d_emb)
    np.save(q_path, q_emb)
    return d_emb, q_emb, enc_s


def search_dense(doc_emb: np.ndarray, row_ids: np.ndarray, q_emb: np.ndarray):
    x = np.ascontiguousarray(doc_emb[row_ids], dtype="float32")
    index = faiss.IndexFlatIP(x.shape[1])
    index.add(x)
    t0 = time.perf_counter()
    scores, idx = index.search(np.ascontiguousarray(q_emb, dtype="float32"), min(TOPK, len(row_ids)))
    search_s = time.perf_counter() - t0
    ids_out = [row_ids[r].tolist() for r in idx]
    scores_out = [s.astype(np.float64).tolist() for s in scores]
    return ids_out, scores_out, search_s


def cv_weighted_rrf(lex_ids, dense_ids, gold_rows, folds):
    n = len(gold_rows)
    oof_ranked: list[list[int]] = [[] for _ in range(n)]
    chosen: list[dict] = []
    alpha_grid = [0.3, 0.4, 0.5, 0.6, 0.65, 0.7, 0.75, 0.8]
    k0_grid = [10, 20, 40, 60]

    # Precompute per-query ndcg@10 for each (alpha, k0) once
    cache = {}
    for a in alpha_grid:
        for k0 in k0_grid:
            ranked = weighted_rrf_fuse(lex_ids, dense_ids, alpha=a, k0=k0, depth=TOPK)
            ndcg = score_ranking(ranked, gold_rows)["ndcg@10"]
            cache[(a, k0)] = (ranked, ndcg)

    for f in range(5):
        tr = folds != f
        va = np.where(folds == f)[0]
        best_cfg = max(cache.keys(), key=lambda c: float(cache[c][1][tr].mean()))
        chosen.append({"fold": f, "alpha": best_cfg[0], "k0": best_cfg[1]})
        ranked = cache[best_cfg][0]
        for idx in va:
            oof_ranked[idx] = ranked[idx]
    return oof_ranked, chosen


def cv_convex(lex_ids, lex_scores, dense_ids, dense_scores, gold_rows, folds, norm: str):
    n = len(gold_rows)
    oof_ranked: list[list[int]] = [[] for _ in range(n)]
    chosen: list[dict] = []
    alpha_grid = [0.15, 0.25, 0.35, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85]

    cache = {}
    for a in alpha_grid:
        ranked = convex_fuse(lex_ids, lex_scores, dense_ids, dense_scores, alpha=a, norm=norm, depth=TOPK)
        ndcg = score_ranking(ranked, gold_rows)["ndcg@10"]
        cache[a] = (ranked, ndcg)

    for f in range(5):
        tr = folds != f
        va = np.where(folds == f)[0]
        best_a = max(cache.keys(), key=lambda a: float(cache[a][1][tr].mean()))
        chosen.append({"fold": f, "alpha": best_a})
        ranked = cache[best_a][0]
        for idx in va:
            oof_ranked[idx] = ranked[idx]
    return oof_ranked, chosen


def cv_adaptive_margin(lex_ids, lex_scores, dense_ids, dense_scores, gold_rows, folds, norm: str):
    n = len(gold_rows)
    oof_ranked: list[list[int]] = [[] for _ in range(n)]
    oof_alphas = np.zeros(n, dtype=np.float64)
    chosen: list[dict] = []

    kappas = np.array([bm25_sharpness(s) for s in lex_scores], dtype=np.float64)
    tau_grid = [float(np.quantile(kappas, q)) for q in (0.35, 0.50, 0.65)]
    grid = [
        (a_min, a_max, tau, gamma)
        for a_min in (0.20, 0.30, 0.40)
        for a_max in (0.65, 0.75, 0.85)
        if a_max > a_min + 0.15
        for tau in tau_grid
        for gamma in (1.0, 2.0)
    ]

    cache = {}
    for cfg in grid:
        a_min, a_max, tau, gamma = cfg
        ranked, alphas = adaptive_margin_fuse(
            lex_ids,
            lex_scores,
            dense_ids,
            dense_scores,
            alpha_min=a_min,
            alpha_max=a_max,
            tau=tau,
            gamma=gamma,
            norm=norm,
            depth=TOPK,
        )
        ndcg = score_ranking(ranked, gold_rows)["ndcg@10"]
        cache[cfg] = (ranked, alphas, ndcg)

    for f in range(5):
        tr = folds != f
        va = np.where(folds == f)[0]
        best_cfg = max(cache.keys(), key=lambda c: float(cache[c][2][tr].mean()))
        chosen.append(
            {
                "fold": f,
                "alpha_min": best_cfg[0],
                "alpha_max": best_cfg[1],
                "tau": round(best_cfg[2], 3),
                "gamma": best_cfg[3],
            }
        )
        ranked, alphas, _ = cache[best_cfg]
        for idx in va:
            oof_ranked[idx] = ranked[idx]
            oof_alphas[idx] = alphas[idx]
    return oof_ranked, oof_alphas, chosen


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--embedders", nargs="+", default=["bge_small", "gte_modernbert"])
    ap.add_argument("--device", default="auto")
    args = ap.parse_args()

    device = args.device
    print(f"Device: {device} | Python: {platform.python_version()} | Platform: {platform.platform()}", flush=True)

    chunks, qdf, setting_rows, hashes = load_corpus()
    queries = qdf["question"].tolist()
    gold_rows = qdf["gold_rows"].tolist()
    folds = paper_group_folds(qdf["paper"].tolist(), n_splits=5, seed=42)
    filtered_mask = ~qdf["context_dependent"].to_numpy()
    overlaps = qdf["lexical_overlap"].to_numpy()

    print(
        f"Loaded COVID-QA: {len(qdf)} scorable questions ({int(filtered_mask.sum())} context-independent), "
        f"{len(setting_rows['questions_only'])} question-paper chunks, {len(chunks)} total chunks.",
        flush=True,
    )

    cache_dir = HERE / "cache"
    results_dir = HERE / "results"
    results_dir.mkdir(parents=True, exist_ok=True)

    # Encode dense embedders once over the full 64,965-chunk corpus
    dense_embs: dict[str, tuple[np.ndarray, np.ndarray, float]] = {}
    for key in args.embedders:
        print(f"\nEncoding {key} ({EMBEDDERS[key]['model']})...", flush=True)
        dense_embs[key] = encode_dense(
            key, chunks["index_text"].tolist(), queries, cache_dir=cache_dir, device=device
        )
        print(f"  done in {dense_embs[key][2]:.1f}s (0s = cache hit)", flush=True)

    leaderboard_rows = []
    paired_rows = []
    stratified_rows = []
    cv_params: dict[str, dict] = {}
    latency_rows = []

    for setting, rids in setting_rows.items():
        print(f"\n================ SETTING: {setting} ({len(rids)} chunks) ================", flush=True)
        texts_sub = chunks["index_text"].iloc[rids].tolist()

        # 1. Exact baseline BM25 (bm25s, stopwords='en', no stemmer)
        bm25_ids, bm25_scores, bm25_idx_s, bm25_q_s = run_bm25(
            texts_sub, rids, queries, stemmed=False, method="lucene"
        )
        # 2. Stemmed BM25+ (bm25s, stopwords='en', Porter stemmer, method='bm25+')
        bm25p_ids, bm25p_scores, bm25p_idx_s, bm25p_q_s = run_bm25(
            texts_sub, rids, queries, stemmed=True, method="bm25+"
        )
        latency_rows.append({"setting": setting, "method": "bm25", "ms_per_query": bm25_q_s * 1000 / len(queries)})
        latency_rows.append({"setting": setting, "method": "bm25_plus_stemmed", "ms_per_query": bm25p_q_s * 1000 / len(queries)})

        rankings: dict[str, list[list[int]]] = {
            "bm25": bm25_ids,
            "bm25_plus_stemmed": bm25p_ids,
        }
        cv_params[setting] = {}

        for ekey in args.embedders:
            d_emb, q_emb, _ = dense_embs[ekey]
            d_ids, d_scores, d_q_s = search_dense(d_emb, rids, q_emb)
            rankings[f"dense_{ekey}"] = d_ids
            latency_rows.append({"setting": setting, "method": f"dense_{ekey}", "ms_per_query": d_q_s * 1000 / len(queries)})

            # Baseline RRF k=60
            t0 = time.perf_counter()
            rankings[f"rrf_bm25_{ekey}"] = rrf_fuse(bm25_ids, d_ids, depth=TOPK, k0=60)
            rrf_ms = (time.perf_counter() - t0) * 1000 / len(queries)
            latency_rows.append({"setting": setting, "method": f"rrf_bm25_{ekey}", "ms_per_query": rrf_ms})

            # Weighted RRF (5-fold paper-grouped CV)
            wrrf_ranked, wrrf_cfg = cv_weighted_rrf(bm25_ids, d_ids, gold_rows, folds)
            rankings[f"wrrf_bm25_{ekey}"] = wrrf_ranked
            cv_params[setting][f"wrrf_bm25_{ekey}"] = wrrf_cfg

            # Convex TMM (theoretical-min max-norm, 5-fold paper-grouped CV)
            cc_tmm_ranked, cc_tmm_cfg = cv_convex(bm25_ids, bm25_scores, d_ids, d_scores, gold_rows, folds, norm="tmm")
            rankings[f"cc_tmm_bm25_{ekey}"] = cc_tmm_ranked
            cv_params[setting][f"cc_tmm_bm25_{ekey}"] = cc_tmm_cfg

            t_tmm = time.perf_counter()
            convex_fuse(bm25_ids, bm25_scores, d_ids, d_scores, alpha=cc_tmm_cfg[0]["alpha"], norm="tmm", depth=TOPK)
            latency_rows.append({"setting": setting, "method": f"cc_tmm_bm25_{ekey}", "ms_per_query": (time.perf_counter() - t_tmm) * 1000 / len(queries)})

            # Convex MinMax (5-fold paper-grouped CV)
            cc_mm_ranked, cc_mm_cfg = cv_convex(bm25_ids, bm25_scores, d_ids, d_scores, gold_rows, folds, norm="minmax")
            rankings[f"cc_minmax_bm25_{ekey}"] = cc_mm_ranked
            cv_params[setting][f"cc_minmax_bm25_{ekey}"] = cc_mm_cfg

            # Measure single-pass inference latency for CC-MinMax
            t_cc = time.perf_counter()
            convex_fuse(bm25_ids, bm25_scores, d_ids, d_scores, alpha=cc_mm_cfg[0]["alpha"], norm="minmax", depth=TOPK)
            latency_rows.append({"setting": setting, "method": f"cc_minmax_bm25_{ekey}", "ms_per_query": (time.perf_counter() - t_cc) * 1000 / len(queries)})

            # Convex Z-Score (5-fold paper-grouped CV)
            cc_z_ranked, cc_z_cfg = cv_convex(bm25_ids, bm25_scores, d_ids, d_scores, gold_rows, folds, norm="zscore")
            rankings[f"cc_zscore_bm25_{ekey}"] = cc_z_ranked
            cv_params[setting][f"cc_zscore_bm25_{ekey}"] = cc_z_cfg

            # Adaptive Margin-Gated Convex Fusion (5-fold paper-grouped CV, MinMax norm)
            amg_ranked, amg_alphas, amg_cfg = cv_adaptive_margin(
                bm25_ids, bm25_scores, d_ids, d_scores, gold_rows, folds, norm="minmax"
            )
            rankings[f"amg_cc_bm25_{ekey}"] = amg_ranked
            cv_params[setting][f"amg_cc_bm25_{ekey}"] = amg_cfg
            t_amg = time.perf_counter()
            adaptive_margin_fuse(
                bm25_ids,
                bm25_scores,
                d_ids,
                d_scores,
                alpha_min=amg_cfg[0]["alpha_min"],
                alpha_max=amg_cfg[0]["alpha_max"],
                tau=amg_cfg[0]["tau"],
                gamma=amg_cfg[0]["gamma"],
                norm="minmax",
                depth=TOPK,
            )
            latency_rows.append({"setting": setting, "method": f"amg_cc_bm25_{ekey}", "ms_per_query": (time.perf_counter() - t_amg) * 1000 / len(queries)})

            # Stemmed BM25+ + Adaptive Margin-Gated Convex Fusion (MinMax norm)
            amg_stem_ranked, _, amg_stem_cfg = cv_adaptive_margin(
                bm25p_ids, bm25p_scores, d_ids, d_scores, gold_rows, folds, norm="minmax"
            )
            rankings[f"amg_cc_bm25plus_{ekey}"] = amg_stem_ranked
            cv_params[setting][f"amg_cc_bm25plus_{ekey}"] = amg_stem_cfg

        # Score all methods
        scored = {name: score_ranking(r, gold_rows) for name, r in rankings.items()}
        bm25_ndcg = scored["bm25"]["ndcg@10"]

        for name, m in scored.items():
            ndcg = m["ndcg@10"]
            lo, hi = boot_ci(ndcg)
            diff_b, d_lo, d_hi, wins, losses, sig = paired_boot(ndcg, bm25_ndcg)
            beats_bm25 = bool(d_lo > 0.0)
            leaderboard_rows.append(
                {
                    "setting": setting,
                    "method": name,
                    "hit@10": float(m["hit@10"].mean()),
                    "recall@10": float(m["recall@10"].mean()),
                    "mrr@10": float(m["mrr@10"].mean()),
                    "ndcg@10": float(ndcg.mean()),
                    "ndcg@10_ci_low": lo,
                    "ndcg@10_ci_high": hi,
                    "ndcg@10_filtered": float(ndcg[filtered_mask].mean()),
                    "delta_vs_bm25": diff_b,
                    "delta_ci_low": d_lo,
                    "delta_ci_high": d_hi,
                    "wins_vs_bm25": wins,
                    "losses_vs_bm25": losses,
                    "beats_bm25": beats_bm25,
                    "n": len(qdf),
                }
            )
            if name != "bm25":
                paired_rows.append(
                    {
                        "setting": setting,
                        "method": name,
                        "baseline": "bm25",
                        "delta_ndcg@10": diff_b,
                        "ci_low": d_lo,
                        "ci_high": d_hi,
                        "wins": wins,
                        "losses": losses,
                        "significant": sig,
                    }
                )
            # Stratified by lexical overlap bucket
            for bucket, mask in (
                ("low (<=0.25)", overlaps <= 0.25),
                ("mid (0.25-0.50)", (overlaps > 0.25) & (overlaps <= 0.50)),
                ("high (>0.50)", overlaps > 0.50),
            ):
                stratified_rows.append(
                    {
                        "setting": setting,
                        "bucket": bucket,
                        "n": int(mask.sum()),
                        "method": name,
                        "ndcg@10": float(ndcg[mask].mean()),
                        "hit@10": float(m["hit@10"][mask].mean()),
                    }
                )

        # Print concise table for this setting
        df_s = pd.DataFrame([r for r in leaderboard_rows if r["setting"] == setting]).sort_values(
            "ndcg@10", ascending=False
        )
        print(
            df_s[["method", "hit@10", "mrr@10", "ndcg@10", "delta_vs_bm25", "beats_bm25"]].to_string(
                index=False, float_format=lambda x: f"{x:.4f}"
            ),
            flush=True,
        )

    pd.DataFrame(leaderboard_rows).to_csv(results_dir / "leaderboard.csv", index=False)
    pd.DataFrame(paired_rows).to_csv(results_dir / "paired_vs_bm25.csv", index=False)
    pd.DataFrame(stratified_rows).to_csv(results_dir / "stratified_overlap.csv", index=False)
    pd.DataFrame(latency_rows).to_csv(results_dir / "latency.csv", index=False)

    meta = {
        "hf_repo": HF_REPO,
        "data_hashes": hashes,
        "n_questions": int(len(qdf)),
        "n_filtered_questions": int(filtered_mask.sum()),
        "n_chunks_questions_only": int(len(setting_rows["questions_only"])),
        "n_chunks_full": int(len(chunks)),
        "cv_folds": 5,
        "cv_grouping": "paper_id",
        "embedders": args.embedders,
        "device": device,
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cv_selected_params": cv_params,
    }
    (results_dir / "run_meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"\nSaved all results to {results_dir}", flush=True)


if __name__ == "__main__":
    main()
