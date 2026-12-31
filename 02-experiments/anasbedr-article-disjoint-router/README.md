# Query-only retriever routing with held-out source articles

**Stage:** 04-retrieve · **Benchmark:** COVID-QA (full 64,965-chunk corpus with decoys) · **Contributor:** Anas Bedraoui, PhD, University of Texas Rio Grande Valley, TX, USA.

## Question

Can a query-only policy improve retrieval by choosing among the existing recorded BM25, dense and hybrid methods, without using the test question's gold answer, provenance article, or retrieval scores as model features?

This is an offline score replay using the December 13 embedder-comparison per-question results; it is not a new retrieval run, a reranking experiment, or an independent prospective model evaluation. No key or GPU required. No patient data or clinical recommendations are included.

## Method

Use the 1,840 scorable questions across 137 articles, the full-decoy setting and exact chunk-ID relevance. Outer five-fold GroupKFold holds out entire source articles. Inner four-fold grouped validation chooses feature family (query shape or shape plus word/character TF-IDF), Ridge regularization (1, 10, 100), and routing margin (0, 0.01, 0.03, 0.05). All fitted feature transforms and targets are confined to each training fold. The regression predicts improvements over BM25. The test policy chooses one method with the highest predicted utility after the margin. Gold-derived metric values are used as training targets only within training folds and to evaluate held-out predictions, never as test-time input. Article identifiers are used to define the split, not as features.

## Results

| Method | Question-micro nDCG@10 | Article-macro nDCG@10 |
|---|---:|---:|
| BM25 (fixed) | 0.466320 | 0.413122 |
| Hybrid BGE-small (fixed) | 0.459125 | 0.448617 |
| Query router, outer out-of-fold replay | 0.481444 | 0.445084 |

Question-micro gain versus BM25: +0.015124 (+3.24% relative). Conditional 95% paper-cluster bootstrap interval, 20,000 resamples: [+0.005148, +0.025309]. The router selects BM25 on 1,140 questions, hybrid BGE-small on 589, hybrid MedCPT on 73, dense BGE-small on 32, dense MedCPT on 6. The query router does not beat fixed hybrid BGE-small on the article-macro estimand, which is reported explicitly.

A separate descriptive analysis of the existing context-dependent flag found improvement on 1,734 context-independent questions (0.490400 to 0.506836), but no improvement on the 106 context-dependent questions (0.072413 to 0.066071). This flag was not used for routing. The all-method oracle (0.605211) is a non-deployable upper bound, not a claimed result.

## Reproduce

Use Python 3.12, install requirements, then run the notebook step by step. Inputs are downloaded from commit-pinned public URLs and SHA-256 checked. A local cache can be supplied with COVIDQA_SCORES and COVIDQA_QUESTIONS. The output routing_oof.csv contains only public question identifiers, article IDs, routes, and numeric evaluation values. No output from executed notebooks is committed.

## Limits and next step

The benchmark was examined in developing the exploratory policy. Nested article-disjoint CV is stronger than question-random splitting but cannot replace a fresh external test set. The bootstrap conditions on the fixed out-of-fold predictions; it does not fully account for training-procedure variability. No latency, cost, or clinical performance claims are made. A follow-up should execute selected backends directly, track latency, and evaluate a prespecified router on a separate dataset.

The experiment was developed and verified with computational assistance. All inputs are public; the benchmark corpus and its gold text are not redistributed here.
