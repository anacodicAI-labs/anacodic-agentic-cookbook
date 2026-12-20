# Embedder benchmark v2: hard questions, 18 retrievers, retrieval upgrades

**Owner:** Amaresh Hebbar | **Stage:** `04-retrieve` | **Benchmark:** [`anacodicai-labs/covidqa-bench`](https://huggingface.co/datasets/anacodicai-labs/covidqa-bench) | **Follows:** [`amaresh-embedder-comparison`](../amaresh-embedder-comparison/)

## Why this exists

The last two runs found BM25 was the best single retriever on COVID QA (nDCG@10 0.466 on the full corpus, against 0.348 for BGE small and 0.249 for MedCPT). A likely reason: many COVID QA questions copy words from the answer passage, so keyword search wins by default.

This experiment does three things:

1. Builds harder questions that BM25 cannot match by keywords, and adds them to the dataset as a new split.
2. Benchmarks every embedder that runs on a free Colab T4 or a 4 GB laptop GPU, plus free API embedders, on the old and the new questions.
3. Stacks retrieval upgrades (hybrid, learned sparse, rerankers, contextual headers, chunk size) and says which ones should go into the main pipeline.

## Files

| file | what it is |
|---|---|
| `01-build-hard-questions.ipynb` | writes, filters and judges the hard questions with local Ollama models, then opens a PR on the HF dataset |
| `02-embedder-benchmark.ipynb` | runs every retriever, builds the leaderboard and the graphs |
| `03-retrieval-improvements.ipynb` | upgrade ladder, contextual headers, chunk size, and `pipeline_recommendation.md` |
| `covidbench.py` | shared code: data loading, metrics, bootstrap, encoders, indexes, caching |
| `profiles.json` | the `colab`, `kaggle` and `laptop` profiles |
| `kaggle_run.py` | one cell launcher for Kaggle: runs notebook 01, then notebook 02 round 1, and zips the results |
| `embedders.json` | every retriever with its model, prompts and batch size |
| `hard/` | the shared hard question set (written by notebook 01, Step 39) |
| `results/colab/`, `results/laptop/` | outputs, kept apart per machine |

## The hard question splits

| split | what changes | kept only if |
|---|---|---|
| `lexical_gap` | same answer as an original question, words swapped for synonyms or lay terms | word overlap with the passage at most 0.25 |
| `multi_hop` | the answer needs two chunks, from one paper or two | word overlap with the two passages at most 0.5, and the judge confirms both passages are needed |
| `no_anchor` | study names, strains, places, dates and numbers removed | no capitalised names or digits, word overlap at most 0.5 |
| `reasoning` | numeric comparison or a negative finding | the answer span is copied from the passage, word overlap at most 0.5 |

Every kept question also passes a second model as judge: answerable from the passage, same answer as the reference, self contained, not generic, and for `multi_hop` truly needs both passages. Then you hand check 50.

No split is filtered by a retriever's results. An earlier version kept only questions BM25 missed, which made BM25 score near zero by construction; hardness now comes from the question wording (overlap caps), and BM25 ranks are recorded for analysis only. Always report the hard splits next to the original split.

## Retrievers

| family | retrievers | where they run |
|---|---|---|
| lexical | BM25 | both corpora |
| open dense | BGE small (baseline), Qwen3 Embedding 0.6B and 4B, Octen 0.6B, BGE M3 dense, EmbeddingGemma 300M, Nomic Embed v2 MoE, Arctic Embed L v2, Jina v3, GTE ModernBERT | Colab: both corpora. Laptop: 137 papers (BGE small and GTE ModernBERT also on the full corpus). Qwen3 4B is Colab only |
| learned sparse | SPLADE v3, BGE M3 sparse | same as open dense |
| late interaction | AnswerAI ColBERT small (exact MaxSim) | both corpora |
| free API | Gemini Embedding, Voyage 4 large, Cohere Embed v4, Jina v4, Mistral Embed | 137 papers only, skipped without a key |
| hybrid | BM25 + each of the above, RRF k = 60 | wherever both exist |

Two models are gated on HF: `google/embeddinggemma-300m` and `naver/splade-v3`. Accept their licences on the model pages with the same account as your `HF_TOKEN`. If SPLADE v3 access does not come through, set `SPLADE_MODEL=naver/splade-cocondenser-ensembledistil`.

## How to run on Colab

1. Unzip this folder and upload it to Google Drive as `MyDrive/amaresh-embedder-benchmark-v2`.
2. In Colab, open the notebook from Drive and pick `Runtime > Change runtime type > T4 GPU`.
3. Add secrets in the key panel: `HF_TOKEN`, and any of `GEMINI_API_KEY`, `VOYAGE_API_KEY`, `COHERE_API_KEY`, `JINA_API_KEY`, `MISTRAL_API_KEY`. Turn on notebook access for each one.
4. Run notebook 01 once in quick mode (the default) to check the prompts. Then add the secret `BENCH_MODE` with value `full` and run all three notebooks in order.

The cache and results live on Drive, so after a disconnect you rerun the notebook and it continues from the last saved shard.

## How to run on Kaggle

1. New notebook. Settings: Accelerator `GPU T4 x2`, Internet on. Do not pick P100, current PyTorch no longer supports it.
2. Optional: add `HF_TOKEN` under Add-ons > Secrets.
3. Paste this in one cell. Set `BENCH_STAGE` to `quick` first, then `full`.

```python
import os, subprocess
os.environ["BENCH_STAGE"] = "quick"
ROOT = "/kaggle/working/anacodic-agentic-cookbook"
if not os.path.exists(ROOT):
    subprocess.run(f"git clone --depth 1 -b amaresh/hard-questions-round1 https://github.com/amareshhebbar/anacodic-agentic-cookbook.git {ROOT}", shell=True, check=True)
exec(open(f"{ROOT}/02-experiments/amaresh-embedder-benchmark-v2/kaggle_run.py").read())
```

`kaggle_run.py` runs notebook 01, stops Ollama, then runs notebook 02 round 1 (`bm25`, `bge_small`, `qwen3_06b` and their hybrids). Both notebooks are executed with papermill and saved after every cell. At the end it writes `pr17_results_<mode>.zip` with the executed notebooks, `results/kaggle/` and `hard/`.

For the full run use `Save Version > Save & Run All`, so it runs in the background. If it stops at the 12 hour limit, attach the output of that version with `Add Input > Your Work > Notebook Output Files` and run again. `kaggle_run.py` copies the cache and saved calls back before it starts, so finished work is not repeated. Output from a run in the other mode is ignored.

## How to run on the laptop

```bash
cd anacodic-agentic-cookbook/02-experiments/amaresh-embedder-benchmark-v2
python3 -m venv .venv
source .venv/bin/activate
pip install torch --index-url https://download.pytorch.org/whl/cu124
pip install -r requirements.txt jupyter
cp .env.example .env
ollama pull qwen3:4b
ollama pull gemma3:4b
jupyter notebook
```

Fill `HF_TOKEN` and any API keys in `.env`. Leave `BENCH_MODE=quick` for the first run, then set `BENCH_MODE=full`.

Run headless overnight:

```bash
export BENCH_MODE=full
jupyter nbconvert --to notebook --execute --inplace --ExecutePreprocessor.timeout=-1 02-embedder-benchmark.ipynb
jupyter nbconvert --to notebook --execute --inplace --ExecutePreprocessor.timeout=-1 03-retrieval-improvements.ipynb
```

## Order of work

1. Notebook 01 on Colab, quick mode, with a stronger free generator than `qwen3:4b`. Read the examples it prints.
2. Notebook 01, full mode. Aim for at least 250 hard questions in total (the full-mode targets allow up to 1,000).
3. Hand check (see below), then rerun Step 38.
4. Set `PROMOTE_HARD=1` and run Step 39, so both machines use the same questions.
5. Only if the hand check passes: set `OPEN_PR=1` and run Step 42. It prints the PR link on the HF dataset.
6. Notebook 02, full mode, round 1, then round 2 (see below).
7. Notebook 03, full mode, on the best retriever from round 2.

### Hand check

The notebook writes `hand_check.csv` with 50 questions drawn at random from the hard set
(20 `lexical_gap`, 10 each of the other types). The generator wrote the questions and reference
answers; the hand check measures how many of them are correct. For each row:

| Check | Mark `n` when |
|---|---|
| Answerable | the passage does not contain the answer |
| Reference answer | the reference answer does not answer the question |
| Self contained | the question only makes sense next to the passage |

Put `y` or `n` in `ok`, and a short note for every `n`. Then:

| Share ok | Action |
|---|---|
| 90% or more | publish, and state the share on the dataset card |
| 70% to 90% | fix the most common failure (prompt or judge), regenerate, check again |
| under 70% | do not publish; use a stronger generator |

### Retriever rounds

| Round | Retrievers (`BENCH_EMBEDDERS`) | Why |
|---|---|---|
| 1 | `bm25`, `bge_small`, `qwen3_06b`, hybrid | baseline comparable with earlier runs, plus one strong model that fits free Colab |
| 2 | `bge_m3_dense`, `bge_m3_sparse`, `embeddinggemma`, `gte_modernbert`, `arctic_l_v2`, `nomic_v2`, `octen_06b`, `splade_v3`, `colbert_small`, `qwen3_4b` (Colab GPU) | the rest of the open models |
| 2 | rerankers `bge-reranker-v2-m3`, Qwen3 reranker on the best first stage | step 4 of the ladder |

All round 1 and round 2 models are open weights and run locally at no cost. `embeddinggemma` and
`splade_v3` need the licence accepted on Hugging Face first. `jina_v3` is CC BY-NC (research use
only).

API embedders (`gemini`, `voyage_4_large`, `cohere_v4`, `jina_api`, `mistral_embed`) are optional.
Use them only on a free tier with no card on file, and skip any that would need billing.

## Useful settings

| variable | effect |
|---|---|
| `BENCH_PROFILE` | `colab` or `laptop`; picked automatically |
| `BENCH_MODE` | `quick` (150 questions per split, few models) or `full` |
| `BENCH_EMBEDDERS` | run only these keys, for example `bm25,qwen3_06b,splade_v3` |
| `SHOWCASE_IDS` | choose the 8 questions for Graph 1 yourself |
| `BEST_DENSE`, `BEST_SPARSE` | force the models used in notebook 03 |
| `VOYAGE_4_LARGE_RPM`, `VOYAGE_4_LARGE_TPM` | raise the Voyage limits if you add a card to the account |

## Outputs (in `results/<profile>/`)

| file | answers |
|---|---|
| `dashboard.html` | everything in one page: headline numbers, all graphs, the showcase questions, the top 20 |
| `graph2_leaderboard.html` | Graph 2: every retriever on every split, with CIs (menu: corpus, hybrids) |
| `graph2b_recall_at_k.html` | how deep each retriever must go to find the gold chunk |
| `graph1a_showcase_ranks.html` | Graph 1: rank of the gold chunk for 8 complex questions, every retriever |
| `graph1b_repeat_calls.html` | Graph 1: the same question asked 8 times, cold vs warm latency and result stability |
| `graph3_upgrade_ladder.html` | what each upgrade step adds |
| `graph4_context_headers.html`, `graph5_chunk_size.html` | the two indexing experiments |
| `findings.txt` | plain text summary of notebook 02 |
| `pipeline_recommendation.md` | the list of upgrades to bring to the team |
| `leaderboard.csv`, `per_query.csv.gz`, `cost.csv`, `probe_summary.csv`, `ladder.csv` | the numbers behind every graph |
| `run_meta.json`, `improve_meta.json` | config, hardware, data hashes, library versions |

PNG copies of each graph are saved next to the HTML when Kaleido can find Chrome.

## Metrics

| metric | meaning |
|---|---|
| nDCG@10 | main score, rewards the gold chunk near the top (0 to 1) |
| Hit@10 | at least one gold chunk in the top 10 |
| Recall@k | share of gold chunks in the top k |
| All@10 | every gold chunk in the top 10, the real success measure for `multi_hop` |
| `beats_bm25` | the paired 95% CI of the difference with BM25 is above zero |
| `tied_with_best` | the difference with the leader is not statistically real |

Notebook 02 also checks that BM25 and BGE small reproduce the earlier numbers (0.581 and 0.427 on the 137 papers, 0.466 and 0.348 on the full corpus) in full mode.

## How to improve retrieval

Notebook 03 measures the first four of these. The rest are written up as next steps.

| technique | what it fixes | tested here |
|---|---|---|
| Stronger embedder (Qwen3, Octen, BGE M3) | BGE small is weak on paraphrased questions | yes, notebook 02 |
| Hybrid with RRF (BM25 + dense) | dense misses exact terms, BM25 misses synonyms | yes, ladder step 3 |
| Learned sparse in the hybrid (SPLADE, BGE M3 sparse) | BM25 has no synonyms; SPLADE adds expanded terms and stays keyword fast | yes, ladder step 4 |
| Cross encoder or LLM reranker on the top 50 | first stage order is noisy; a reranker reads question and chunk together | yes, ladder steps 5 and 6 |
| Contextual headers (paper title and section before each chunk) | chunks lose the context of which paper and section they came from | yes, notebook 03 |
| Chunk size (256, 512, 1024) | small chunks lose context, large chunks dilute the match | yes, notebook 03 |
| HyDE or LLM query rewriting | lay or anchor free questions do not match paper wording | next step |
| Knowledge graph over papers | questions that link facts across papers (`multi_hop`) | next step, only for multi hop |
| Fine tuning the embedder on hard questions with BM25 hard negatives | general embedders are not tuned to this question style | next step, needs a held out paper split |

A knowledge graph is the most expensive option here: it needs LLM extraction over 64,965 chunks and only helps questions that connect several papers. Test it on the `multi_hop` split before considering it for the main pipeline.

## Using this with the retrieval improvement work

`03-retrieval-improvements.ipynb` writes `pipeline_recommendation.md`. It lists each upgrade with its gain, the 95% CI, and the extra latency per query, and marks a step "adopt" only when it helps the hard questions significantly without hurting the original questions. That file is the shared input for deciding what goes into the main pipeline.

## Known gaps

* The hard questions are written by a local model. The hand check reports how many are acceptable.
* `no_anchor` questions can still match other papers that were not labelled gold. The judge removes generic ones, but some false negatives remain.
* API models are scored on the 137 papers only.
* The chunk size test splits or merges the production chunks. It is not a full Docling parse.
* Rerankers only reorder the top 50 of the first stage.

## Licences

The dataset keeps its own licences (COVID QA from deepset, Apache 2.0; PMC open access papers). Jina v3 and the Jina API free tier are for non commercial use. EmbeddingGemma follows the Gemma terms.
