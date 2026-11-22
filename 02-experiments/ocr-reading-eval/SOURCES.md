# Where the code came from

Code was copied, not rewritten, so contributors test and improve what already
runs in production instead of rebuilding it.

Snapshot taken 2026-11-22 from:
- **manu-script**: `src/manuscript/`
- **terrier-ta**: `main` @ `41d382cf`

## `ocr_lib/` — importable, used by the notebooks

| File here | Copied from | Change made |
|---|---|---|
| `metrics.py` | manu-script `src/manuscript/eval/metrics.py` | none |
| `ocr_cleaner.py` | manu-script `src/manuscript/engine/ocr_cleaner.py` | none |
| `line_quality.py` | manu-script `src/manuscript/engine/line_quality.py` | import path only |
| `consensus.py` | manu-script `src/manuscript/engine/consensus.py` | import path only |
| `route_and_grade.py` | manu-script `src/manuscript/engine/quality.py` | renamed; no code change |
| `upload_cascade.py` | terrier-ta `src/terrier_ta/services/upload_extract.py` | import paths; `SUPPORTED_LANGUAGES` inlined; the default vision reader returns `""` so nothing paid runs unless a notebook passes one |
| `submission_text_extract.py` | terrier-ta `src/terrier_ta/services/submission_text_extract.py` | none |
| `orientation.py` | manu-script `src/manuscript/engine/orientation.py` | rewritten as a 10-line helper that takes the angle as an argument (the original reads app settings) |
| `vision.py` | prompts from terrier-ta `src/terrier_ta/services/claude_ocr_service.py` | production prompts copied as-is; `VERBATIM_PROMPT` is new; a minimal OpenAI caller |

## Not copied here

Files that depend on each app's settings, database or models stay in their
project repos: the Kraken engine wrapper, the engine bake-off loop, the gold-page
loader, the Docling layout adapter, and the translation quality checks. Ask the
lab lead for read access if you need one of them as a pattern.

## Taking a result back

When a notebook shows an improvement, port the change back into the project repo
file listed above (not the copy here) and open a PR there, quoting the
notebook's before/after numbers.
