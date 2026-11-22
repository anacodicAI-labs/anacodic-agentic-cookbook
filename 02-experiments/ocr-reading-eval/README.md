# OCR reading eval

**Owner:** unassigned (rename the folder to `<name>-ocr-reading-eval` when someone picks it up)

One place to test how we turn page images into text, before changes go into
the two projects that depend on it:

- **manu-script** — 1833 printed Hebrew book; translation must never invent text.
- **terrier-ta** — student submissions (typed, scanned, handwritten); a reader
  must never "fix" a student's mistake, or a wrong answer gets marked right.

The existing code from both repos is already here (`ocr_lib/`, see
[SOURCES.md](SOURCES.md)). Start by testing and improving it, not rewriting it.

## The pipeline being tested

```
 upload ─► 02 route ─► 03 image prep ─► 04 reader ─► 06 withhold ─► 07 consensus ─► text
            │                             │            [illegible]    2 readers agree?
            text/Word/notebook: parse     RapidOCR,                   no → human review
            digital PDF: text layer       Kraken, vision model...
                                          05: does it invent or correct?
 scored at every step against gold (01) ──────────────► 08 one scoreboard
```

## Notebooks

| # | Notebook | Question | Status |
|---|---|---|---|
| 00 | `00_test_data` | what we test on | runs |
| 01 | `01_gold_and_metrics` | how wrong is a reader (CER/WER) | runs; Hebrew gold TODO |
| 02 | `02_route_the_input` | which reader for which file | runs |
| 03 | `03_image_prep` | do rotation / resolution help | images run; measuring TODO |
| 04 | `04_engine_bakeoff` | which engine wins | TODO (install engines) |
| 05 | `05_hallucination_trap` | does vision invent or correct | check runs; model run TODO (key) |
| 06 | `06_withhold_illegible` | mark unreadable lines | Hebrew runs; English TODO |
| 07 | `07_two_reader_consensus` | trust when two readers agree | mechanics run; real engines TODO |
| 08 | `08_end_to_end` | one scoreboard | baseline runs with stub readers |

Every notebook follows [../NOTEBOOK_STANDARD.md](../NOTEBOOK_STANDARD.md):
one action per cell, a Step header before each cell, and `TODO` steps where work
is open. All of them run top to bottom with no API key.

## Test data

| Folder | What | Gold? |
|---|---|---|
| `test-data/manuscript/` | 10 pages (text for all 10, page images for 006, 007, 011 and 013) of *Ayil Meshulash* (Vilna, 1833), public domain via HathiTrust, with HathiTrust's own OCR text | no — `gold/manuscript/` needs a Hebrew reader |
| `test-data/student/` | synthetic answers: .txt, .py, .docx, .ipynb, digital PDF, printed scans, image-only PDF; with planted mistakes (`2 + 2 = 5`, `recieve`, a code bug) | yes, exact (`gold/student/`) |
| `test-data/traps/` | upside-down, blurry, low-resolution, smudged line, blank page, Hebrew page at 1/3 resolution | yes, where meaningful |
| `test-data/handwriting/` | calligraphic-font stand-ins only | yes; **real handwriting still needed** |

Rebuild the synthetic files with `python test-data/make_synthetic_data.py`.

**No real student work goes in this folder.** The cookbook is public and real
submissions are protected (FERPA).

## Open work, in order

1. **Gold**: 3 verified Hebrew pages (notebook 01) and 5–10 real handwritten sheets (notebook 00).
2. **Bake-off**: install engines and fill notebook 04.
3. **Trap**: run notebook 05 with a vision key; decide whether `VERBATIM_PROMPT` replaces the production prompt.
4. **English withholding** for terrier-ta (notebook 06, Step 6).
5. **Scoreboard** (notebook 08), then port winners back (see SOURCES.md).

## Results

Baseline (notebook 08, stub readers, no engines installed):

- Born-digital files (.txt, .py, .docx, digital PDF) read exactly: CER 0.00.
- Every scan and photo reads as empty (CER 1.00): no OCR engine is plugged in yet. This is the gap notebook 04 fills.
- `typed_04.ipynb` scores CER 0.34 only because terrier-ta's notebook parser adds `[Cell N — code]` labels the gold text does not have. Decide whether the gold should include them; it is not a reading error.
- On the Hebrew pages, `classify_route` returns `regular` for all 10, by design when there is no engine opinion (see the comment in `ocr_lib/route_and_grade.py`). Median line length mostly separates prose (26–67) from table/diagram pages (1–5), with page 020 in between at 13, so it is not acted on alone.
