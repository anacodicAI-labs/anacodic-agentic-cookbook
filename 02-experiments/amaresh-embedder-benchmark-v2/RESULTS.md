# Round 1 results: hard questions by word overlap

Run on Kaggle, 2x Tesla T4, profile `kaggle`, mode `full`, seed 42, 20 December 2026.
Generator `qwen3:8b`, judge `gemma3:12b`. Bootstrap 2,000 iterations. Hybrid is RRF with k = 60.

Status: the hard set did not pass the hand check (46%). Under 70% the plan is a stronger generator, so these numbers are provisional and nothing is published to Hugging Face.

## 1. Hard question set

909 questions from 2,518 candidates. Questions are kept by word overlap caps per type, code rules and the judge. BM25 ranks are recorded only and are not used to filter.

| type | candidates | passed rules | judge kept | final | target |
|---|---|---|---|---|---|
| lexical_gap | 1021 | 617 | 506 | 475 | 500 |
| multi_hop | 600 | 278 | 244 | 134 | 200 |
| no_anchor | 450 | 362 | 307 | 150 | 150 |
| reasoning | 447 | 353 | 297 | 150 | 150 |
| total | 2518 | 1610 | 1354 | 909 | 1000 |

![funnel](figures/fig1_question_funnel.png)

multi_hop is short because the 244 judge approved pairs sit in few papers (one paper is in 76 of them, another in 55) and the final step caps each paper at 8 questions.

## 2. Hand check

50 questions (20 lexical_gap, 10 per other type), first pass, marks and notes in `results/kaggle/hand_check.csv`.

| type | acceptable |
|---|---|
| lexical_gap | 11 of 20 |
| multi_hop | 1 of 10 |
| no_anchor | 5 of 10 |
| reasoning | 6 of 10 |
| total | 23 of 50 (46%) |

![hand check](figures/fig7_hand_check.png)

Main failure patterns:

1. Not self contained: "the virus", "the region", "the vessel" with no name (lexical_gap).
2. multi_hop: two questions joined with "and" or a second question mark, or the answer needs only one passage, or the combined answer is not in the spans.
3. no_anchor: once names and numbers are removed the question no longer points to one passage.
4. reasoning: two answers state the opposite of what the question asks; two are lookups, not comparisons.
5. Textbook facts that many chunks share.

The judge passed all of these, so the judge prompt needs stricter self containment and one question checks, not only a stronger generator.

## 3. Round 1 retrievers, nDCG@10 (95% CI)

### 137 papers (`questions_only`, 5,949 chunks)

| split | n | BM25 | BGE small v1.5 | BM25 + BGE small |
|---|---|---|---|---|
| original | 1840 | **0.581** (0.562 to 0.599) | 0.428 (0.409 to 0.446) | 0.544 (0.526 to 0.562) |
| hard, all | 909 | 0.121 (0.105 to 0.137) | **0.290** (0.267 to 0.312) | 0.222 (0.203 to 0.243) |
| lexical_gap | 475 | 0.040 | **0.235** | 0.134 |
| multi_hop | 134 | 0.204 | **0.388** | 0.331 |
| no_anchor | 150 | 0.162 | **0.317** | 0.305 |
| reasoning | 150 | 0.260 | **0.350** | 0.324 |

### Full corpus (`full_with_decoys`, 64,965 chunks)

| split | BM25 | BGE small v1.5 | BM25 + BGE small |
|---|---|---|---|
| original | **0.466** | 0.348 | 0.459 |
| hard, all | 0.072 | **0.204** | 0.162 |
| lexical_gap | 0.019 | **0.150** | 0.093 |
| multi_hop | 0.138 | **0.322** | 0.253 |
| no_anchor | 0.067 | **0.226** | 0.219 |
| reasoning | 0.187 | **0.246** | 0.242 |

![by split](figures/fig2_ndcg_by_split.png)

![original vs hard](figures/fig3_original_vs_hard.png)

![gain over BM25](figures/fig4_delta_vs_bm25.png)

![decoys](figures/fig5_decoy_effect.png)

![BM25 gold rank](figures/fig6_bm25_gold_rank.png)

multi_hop All@10 (both gold chunks in the top 10), 137 papers: BM25 0.090, BGE small 0.261, hybrid 0.239.

## 4. Reproduction check

| setting | retriever | earlier | now |
|---|---|---|---|
| questions_only | BM25 | 0.5808 | 0.5808 |
| full_with_decoys | BM25 | 0.4663 | 0.4663 |
| questions_only | BGE small v1.5 | 0.4268 | 0.4275 |
| full_with_decoys | BGE small v1.5 | 0.3480 | 0.3481 |

## 5. Findings

1. On the original split BM25 still wins (0.581 vs 0.428). The original split behaves as before.
2. On every hard split BGE small beats BM25 with a CI on the difference above zero, in both corpus settings.
3. BM25 still ranks the gold chunk in its top 10 for part of the hard set (see the rank plot), so the set is no longer built against BM25.
4. The largest gap is lexical_gap (0.040 vs 0.235). The smallest is reasoning (0.260 vs 0.350).
5. The RRF hybrid is below BGE small alone on every hard split. Fusion weights are worth testing in round 2.
6. Decoys cost BM25 40% on hard questions (0.121 to 0.072) and BGE small 30% (0.290 to 0.204).
7. With 54% of the hand checked questions not acceptable, absolute scores on the hard split are low partly because of bad questions. The ranking of retrievers is the more reliable signal for now.

## 6. Not in this run

* Qwen3 Embedding 0.6B: out of GPU memory twice on the T4; a third run with batch 8 stopped at shard 4 of 16. Moves to round 2.
* Round 2 models and rerankers.
* Hugging Face publish.

## 7. Next steps

1. Stronger generator and a stricter judge prompt (self contained, one question, answer inside the spans), as the hand check rule says for under 70%.
2. Pick multi_hop pairs evenly across papers so the per paper cap does not cut the set.
3. Regenerate, hand check 50 again, then rerun round 1 with Qwen3 0.6B included.

## Files

* `results/kaggle/`: leaderboard, findings, per query scores, dashboard and graphs (HTML), hand check
* `hard/hard_questions.jsonl`, `hard/hard_questions_meta.json`
* `figures/`: PNG graphs, rebuilt with `python make_figures.py`
