# Multi-hop retrieval

Does our search find **all** the evidence a question needs, when that evidence sits in two or more
passages? And can graph-based retrieval do better than keyword and embedding search?

This follows the chunking experiments in `../maanas-chunking-eval/`, where fixed, Docling and
Docling-with-labels chunking tied at about 68% Recall@5 on COVID-QA. COVID-QA questions need one
passage each, so the next test uses questions that need several.

## Data

Medical subset of [GraphRAG-Bench](https://huggingface.co/datasets/GraphRAG-Bench/GraphRAG-Bench)
([paper](https://arxiv.org/abs/2506.05690)), **Complex Reasoning** questions (509). Each question
lists the evidence sentences its answer rests on. The corpus is one long clinical guideline text.

The notebooks download the data at run time. Nothing from the dataset is committed here: the
dataset card does not state a licence, so use it from the source.

## Notebooks

| # | Notebook | What it measures | Status |
|---|---|---|---|
| 01 | `01-graphrag-bench-baseline.ipynb` | BM25, BGE small and hybrid (RRF): evidence recall@10 and all-evidence@10, paired CI | first run done |
| 02 | `02-hipporag2.ipynb` | HippoRAG 2 on the same questions and scoring | to do |

## First results (notebook 01, 300-word chunks, 699 chunks)

| Method | evidence recall@10 | all evidence@10 |
|---|---|---|
| BM25 | 0.623 | 0.411 |
| BGE small v1.5 | 0.521 | 0.295 |
| Hybrid (RRF) | 0.623 | 0.402 |

BGE small minus BM25 (recall@10): -0.103 (95% CI -0.174 to -0.031). Hybrid minus BM25: +0.000
(-0.053 to +0.052). n = 112 questions: only 711 of 1,757 evidence sentences (40%) could be located
in a chunk by word overlap, and 112 questions have located evidence in two or more different
chunks. Raising that share is the first task below.

## Metrics

- **evidence recall@10**: share of a question's evidence chunks that appear in the top 10.
- **all evidence@10**: share of questions where every evidence chunk is in the top 10. A multi-hop
  answer needs all of them, so this is the main number.

## Known gaps

- Evidence sentences are located in chunks by word overlap (at least 80% of content words), not by
  hand. Notebook 01 prints the located share.
- One chunker (300-word windows, 50 overlap).
- No reranker yet.

## Next

1. Locate more evidence: 60% of evidence sentences are paraphrased and miss the 80% word-overlap
   rule. Try embedding similarity between each evidence sentence and each chunk, check 20 matches
   by hand, then rerun with more questions.
2. Add a reranker (`BAAI/bge-reranker-v2-m3`) on the hybrid top 50 and score again.
3. Notebook 02: HippoRAG 2, same questions, same scoring.
