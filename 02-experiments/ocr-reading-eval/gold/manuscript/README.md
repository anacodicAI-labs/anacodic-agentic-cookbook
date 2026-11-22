# Hebrew gold pages (empty: needs a Hebrew reader)

Until a page here is verified, every Hebrew accuracy number is an estimate.

Layout (same as manu-script `eval/README.md`):

```
gold/manuscript/page_006/
    source_gold.txt   hand-corrected Hebrew transcription
    meta.json         {"verified_by": "...", "date": "YYYY-MM-DD", "language": "he", "notes": "..."}
```

How to add one:
1. Copy `test-data/manuscript/hathitrust_text/page_NNN.txt` to `page_NNN/source_gold.txt`.
2. A Hebrew reader corrects it line by line against `test-data/manuscript/images/page_NNN.jpg`
   (the image is stored upside down: rotate it 180° to read).
3. Fill in `meta.json`.

Start with: page_006 (two type sizes), page_007 (prose), page_011 (table).
