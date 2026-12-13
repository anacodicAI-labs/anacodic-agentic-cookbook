# Multi-hop retrieval

Does our search find **all** the evidence a question needs, when that evidence sits in two or more
passages? And can graph-based retrieval do better than keyword and embedding search?

This follows the chunking experiments in `../maanas-chunking-eval/`, where fixed, Docling and
Docling-with-labels chunking tied at about 68% Recall@5 on COVID-QA. COVID-QA questions need one
passage each, so the next test uses questions that need several.

## Data

Medical subset of [GraphRAG-Bench](https://huggingface.co/datasets/GraphRAG-Bench/GraphRAG-Bench)
([paper](https://arxiv.org/abs/2506.05690)), **Complex Reasoning** questions (509). Each question
lists the evidence sentences its answer rests on. The corpus is one combined text of NCCN-derived clinical guidelines covering several cancers.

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

## Concepts

**Multi-hop question.** The answer needs two or more passages joined. Example: "Which drug helps
against the virus first reported in Wuhan?" needs passage A (the virus is SARS-CoV-2) and passage B
(remdesivir treats SARS-CoV-2). Neither answers it alone.

**Why normal search struggles.** BM25 and embedding search score each passage against the question
on its own. Passage B never mentions Wuhan, so it can rank low even though the answer needs it.

**Baseline first.** BM25, an embedder and hybrid are scored before any graph method, so a graph
result has a bar to beat. A graph method counts only if it raises all-evidence@10 with a paired 95%
CI above zero.

**Reranker.** A cross-encoder reads the question and each candidate passage together and re-scores
the top 50 from the first stage. Slower than search, so it runs on a short list only.

**Graph retrieval (HippoRAG 2).** An LLM extracts entities and relations from the passages into a
graph. At query time it starts from the entities in the question and spreads through the graph
(personalized PageRank) to reach connected passages, including ones that share no words with the
question.

**Evidence matching and its bias.** The dataset gives evidence as sentences, often reworded from the
corpus. Matching them to chunks by shared words keeps only evidence that shares words with the
text, which is the same bias that favours BM25. Matching by meaning, with a model that is not one of
the retrievers being tested, avoids that.

## Order of work

1. Match evidence by meaning: embed each evidence sentence and each chunk with a model **not** used
   as a retriever here (for example `intfloat/e5-large-v2`), take the best chunk above a similarity
   threshold, and hand check 20 matches. Report the matched share (now 40%).
2. Rerun notebook 01 on the larger question set: BM25, BGE small, hybrid.
3. Add the reranker (`BAAI/bge-reranker-v2-m3`) on the hybrid top 50 and score again.
4. Notebook 02: HippoRAG 2 on the same questions and scoring.
5. Report results by word-overlap group as well as overall.

## Free models

| Step | Model | Cost |
|---|---|---|
| Evidence matching | `intfloat/e5-large-v2` (or another open embedder not under test) | free, local |
| Retrievers | BM25 (`bm25s`), `BAAI/bge-small-en-v1.5` | free, local |
| Reranker | `BAAI/bge-reranker-v2-m3` | free, local (GPU helps; free Colab is enough) |
| HippoRAG 2 graph building | an open LLM run locally, or a free-tier hosted API | free only |
| HippoRAG 2 embeddings | an open embedder, the same one used as the dense retriever | free, local |

No paid API keys. If a step needs a hosted LLM, use a free tier and stay under its limits.
