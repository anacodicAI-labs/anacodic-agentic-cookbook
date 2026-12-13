# Retrieval upgrades for the main pipeline

From `02-experiments/amaresh-embedder-benchmark-v2`, profile `laptop`, mode `quick`, 2026-11-30.
Questions: original 150, lexical_gap 7, multi_hop 5, no_anchor 3, reasoning 1. Scores are nDCG@10 on the 137 question papers unless noted.

## Upgrade ladder

| step | original | hard | change vs previous (hard) | vs BM25 (original / hard) | verdict |
|---|---|---|---|---|---|
| 1 BM25 | 0.623 | 0.031 |  | +0.000 / +0.000 | reference |
| 2 BGE small v1.5 | 0.488 | 0.189 | +0.158 | -0.135 / +0.158 | no clear gain |
| 3 BM25 + dense (RRF) | 0.612 | 0.072 | -0.118 | -0.011 / +0.040 | no clear gain |

## Recommended for the main pipeline

Nothing cleared the bar in this run.

## Tested, no clear gain

* 2 BGE small v1.5
* 3 BM25 + dense (RRF)

## Not run here, worth testing next

* HyDE or LLM query rewriting before retrieval, aimed at the `lexical_gap` and `no_anchor` splits.
* A knowledge graph (entities and relations across papers), only for `multi_hop`; single chunk questions rarely need it.
* Fine tuning the best embedder on the hard question style (hard negatives from BM25), with a held out paper split.
* Larger reranker depth (100) if the first stage Recall@100 is much higher than Recall@50.