# Adaptive Score-Calibrated Hybrid Retrieval on COVID-QA

**Owner:** Junhao Chen (`@yisuanwang`, SIGS, Tsinghua University, Shenzhen) · **Stage:** `04-retrieve` · **Benchmark:** [`anacodicai-labs/covidqa-bench`](https://huggingface.co/datasets/anacodicai-labs/covidqa-bench) · **Follows:** [`amaresh-covidqa-retrieval`](../amaresh-covidqa-retrieval/), [`amaresh-embedder-comparison`](../amaresh-embedder-comparison/)

## Headline Result

Prior COVID-QA retrieval experiments found that **BM25 remained the best retriever** (`nDCG@10 = 0.5808` on the 137 question papers; `0.4663` on the full 64,965-chunk corpus with 1,500 decoy papers) and that **unweighted RRF (`k=60`) hybrid lost to BM25** (`0.5436` / `0.4591`) despite improving `Hit@10` on the decoy corpus (`0.6554` vs `0.6332`).

Replacing rank-only RRF (`k=60`) with **score-calibrated convex fusion (`cc_minmax`)** and **unsupervised query-adaptive margin-gated convex fusion (`amg_cc`)** on the **exact same `bm25s` + `BAAI/bge-small-en-v1.5` candidate pools** — with zero cross-encoder reranker, zero LLM calls, strict **5-fold paper-grouped cross-validation** (`GroupKFold` by `paper_id`), and **`0.06–0.07 ms/query`** fusion latency — moves the COVID-QA `nDCG@10` headline significantly above BM25 in both settings:

| Setting | Method | Hit@10 | MRR@10 | nDCG@10 (95% CI) | Filtered nDCG@10 (n=1,734) | Δ vs BM25 (95% CI) | `beats_bm25` |
|---|---|---:|---:|---|---:|---:|:---:|
| **`full_with_decoys`** (64,965 chunks) | `dense_bge_small` (repro) | 0.5152 | 0.3387 | 0.3480 (0.3304–0.3655) | 0.3676 | −0.1183 (−0.1376 to −0.0995) | False |
| | `rrf_bm25_bge_small` (`k=60`, repro) | 0.6554 | 0.4516 | 0.4591 (0.4399–0.4777) | 0.4835 | −0.0072 (−0.0208 to +0.0063) | False |
| | `bm25` (prior best, repro) | 0.6332 | 0.4704 | 0.4663 (0.4471–0.4851) | 0.4904 | 0.0000 | — |
| | `wrrf_bm25_bge_small` (Weighted RRF, OOF) | 0.6772 | 0.4848 | 0.4862 (0.4678–0.5038) | 0.5112 | +0.0198 (+0.0104 to +0.0288) | **True** |
| | `cc_tmm_bm25_bge_small` (Convex TMM, OOF) | 0.6663 | 0.4949 | 0.4929 (0.4735–0.5115) | 0.5187 | +0.0266 (+0.0197 to +0.0335) | **True** |
| | **`cc_minmax_bm25_bge_small` (Convex MinMax, OOF)** | **0.6804** | 0.5060 | **0.5043 (0.4852–0.5227)** | **0.5306** | **+0.0380 (+0.0289 to +0.0472)** | **True** |
| | **`amg_cc_bm25_bge_small` (Adaptive Margin-Gated, OOF)** | 0.6783 | **0.5062** | **0.5041 (0.4851–0.5230)** | 0.5304 | **+0.0378 (+0.0288 to +0.0473)** | **True** |
| | `amg_cc_bm25_gte_modernbert` (Adaptive + GTE-ModernBERT) | 0.6739 | 0.5062 | 0.5036 (0.4843–0.5228) | 0.5303 | +0.0373 (+0.0276 to +0.0465) | **True** |
| **`questions_only`** (5,949 chunks) | `dense_bge_small` (repro) | 0.6130 | 0.4173 | 0.4268 (0.4087–0.4453) | 0.4505 | −0.1539 (−0.1734 to −0.1350) | False |
| | `rrf_bm25_bge_small` (`k=60`, repro) | 0.7495 | 0.5386 | 0.5436 (0.5249–0.5613) | 0.5710 | −0.0371 (−0.0512 to −0.0229) | False |
| | `bm25` (prior best, repro) | 0.7728 | 0.5830 | 0.5808 (0.5624–0.5990) | 0.6067 | 0.0000 | — |
| | `wrrf_bm25_bge_small` (Weighted RRF, OOF) | 0.7973 | 0.5921 | 0.5927 (0.5748–0.6101) | 0.6190 | +0.0120 (+0.0051 to +0.0187) | **True** |
| | `cc_tmm_bm25_bge_small` (Convex TMM, OOF) | 0.7875 | 0.5959 | 0.5954 (0.5779–0.6127) | 0.6231 | +0.0146 (+0.0086 to +0.0206) | **True** |
| | `cc_minmax_bm25_bge_small` (Convex MinMax, OOF) | **0.8049** | 0.6153 | 0.6121 (0.5943–0.6295) | 0.6407 | +0.0313 (+0.0237 to +0.0386) | **True** |
| | **`amg_cc_bm25_bge_small` (Adaptive Margin-Gated, OOF)** | **0.8049** | **0.6175** | **0.6139 (0.5960–0.6312)** | **0.6430** | **+0.0332 (+0.0250 to +0.0412)** | **True** |
| | `amg_cc_bm25_gte_modernbert` (Adaptive + GTE-ModernBERT) | 0.8000 | 0.6142 | 0.6104 (0.5926–0.6284) | 0.6388 | +0.0296 (+0.0210 to +0.0380) | **True** |

*All 1,840 scorable COVID-QA questions. Baselines (`bm25`, `dense_bge_small`, `rrf_bm25_bge_small`) reproduce `amaresh-covidqa-retrieval` to 4 decimal places (`0.5808`/`0.4663`, `0.4268`/`0.3480`, `0.5436`/`0.4591`). Every tuned method reports strictly out-of-fold (OOF) predictions from 5-fold paper-grouped CV.*

## Why Previous RRF Hybrids Lost — and Why Score Calibration Fixes It

Stratifying the 1,840 questions on `full_with_decoys` by question-to-passage stem overlap reveals the exact mechanism (`results/stratified_overlap.csv`):

| Overlap bucket | `n` | BM25 | Dense (`bge-small`) | RRF (`k=60`) | `cc_minmax` | `amg_cc` |
|---|---:|---:|---:|---:|---:|---:|
| `low (<=0.25)` | 76 | 0.0190 | **0.0614** | 0.0536 | 0.0375 | 0.0398 |
| `mid (0.25–0.50)` | 371 | 0.2039 | 0.2601 | **0.2799** | 0.2675 | 0.2706 |
| `high (>0.50)` | 1,393 | 0.5606 | 0.3870 | 0.5290 (−0.0316) | **0.5928 (+0.0322)** | **0.5916 (+0.0310)** |

1. **RRF (`k=60`) destroys rank-1 lexical precision:** On high-overlap queries (76% of the dataset), BM25 often has a decisive top-1 score margin. RRF compresses rank 1 (`1/61 = 0.01639`) and rank 2 (`1/62 = 0.01613`) to a 1.6% gap, allowing dense decoys to demote exact-match rank-1 hits (`0.5606 -> 0.5290`).
2. **Per-query min-max convex combination (`cc_minmax`) preserves score margins** and beats BM25 on every overlap stratum simultaneously, with zero hyperparameter variance across folds (all 5 folds independently select `alpha = 0.60` on `full_with_decoys`).
3. **Unsupervised adaptive margin gating (`amg_cc`)** computes BM25's relative top-1 margin $\kappa(q) = (s_1 - \bar{s}_{2..10}) / (\bar{s}_{2..10} + \epsilon)$ and routes more weight to dense on flat/lexical-gap queries and more weight to BM25 on peaked anchor queries. It delivers the highest overall `nDCG@10` (`0.6139`) and `MRR@10` (`0.6175`) on `questions_only`, improves low- and mid-overlap strata over fixed `cc_minmax` in both settings, and helps even more when paired with a weaker dense encoder (`gte-modernbert`: `0.4997 -> 0.5036` on `full_with_decoys`, `+0.0564` over RRF).
4. **Negative findings (reported honestly):**
   - `Alibaba-NLP/gte-modernbert-base` alone (`0.3843` / `0.3079`) underperforms `BAAI/bge-small-en-v1.5` (`0.4268` / `0.3480`) on COVID-QA chunks, though it excels on the low-overlap (`<= 0.25`) stratum (`0.1117` vs `0.0935` on `questions_only`; `0.0769` vs `0.0614` with decoys).
   - Porter-stemmed `bm25+` (`0.5766` / `0.4603`) slightly underperforms unstemmed Lucene BM25 (`0.5808` / `0.4663`), likely because stemming conflates distinct biomedical terms.

## Latency Overhead (`results/latency.csv`)

Measured on Apple Silicon (M5 Pro, 1,840 queries, top-100 candidate pools):

| Setting | BM25 search | Dense search (FAISS flat) | RRF (`k=60`) fusion | `cc_minmax` fusion | `amg_cc` fusion |
|---|---:|---:|---:|---:|---:|
| `questions_only` | 0.047 ms/q | 0.008 ms/q | 0.034 ms/q | 0.060 ms/q | 0.067 ms/q |
| `full_with_decoys` | 0.297 ms/q | 0.056 ms/q | 0.032 ms/q | 0.063 ms/q | 0.068 ms/q |

Both score-calibrated methods add `< 0.04 ms/query` over RRF and require no reranker or extra index storage.

## Files

| File | Description |
|---|---|
| `fusion.py` | Pure-Python/NumPy fusion implementations (`rrf_fuse`, `weighted_rrf_fuse`, `convex_fuse`, `adaptive_margin_fuse`, `bm25_sharpness`, `paper_group_folds`) |
| `run_benchmark.py` | End-to-end reproducible runner against `anacodicai-labs/covidqa-bench` with 5-fold paper-grouped CV and paired bootstrap CIs |
| `adaptive_hybrid_retrieval.ipynb` | Step-by-step walkthrough following `02-experiments/NOTEBOOK_STANDARD.md` (offline synthetic verification + full benchmark readout) |
| `tests/test_fusion.py` | Deterministic offline unit tests (rank-inversion check, sharpness routing, paper-group fold disjointness) |
| `results/` | Committed CSVs (`leaderboard.csv`, `paired_vs_bm25.csv`, `stratified_overlap.csv`, `latency.csv`) and `run_meta.json` |

## How to Reproduce

```bash
cd 02-experiments/junhao-adaptive-hybrid-retrieval
pip install -r requirements.txt
pytest tests/test_fusion.py -v                 # offline deterministic unit tests (<1s)
python run_benchmark.py                        # full 1,840-question COVID-QA benchmark
```

## Known Gaps

- Evaluated on the 1,840 original COVID-QA questions (with overlap stratification) rather than the provisional LLM-generated hard splits in PR #18 (not yet published to Hugging Face).
- Fusion operates over top-100 first-stage candidates; recall is bounded by the union of the two top-100 lists.
- Cross-encoder reranking is intentionally excluded to stay orthogonal to the in-progress reranking work (`amaresh-covidqa-retrieval/04-retriever-upgrade.ipynb`); score-calibrated hybrid fusion directly feeds cleaner top-50 candidate sets into any downstream reranker.
