"""Vision-model transcription for scans and handwriting.

The two production prompts are copied from terrier-ta services/claude_ocr_service.py.
VERBATIM_PROMPT is new and untested: it adds the two rules the grading path needs
(do not correct the student, mark what cannot be read). Notebook 05 compares them.

Nothing here runs unless a notebook calls `openai_reader(...)` with a key in the
environment, so importing this module never spends money.
"""
from __future__ import annotations

import base64
import io
import os

# --- copied from terrier-ta (production) ---------------------------------------
PAGE_TRANSCRIBE_PROMPT = """
Transcribe every character on this page exactly as written.
Preserve line breaks and mathematical notation.
Do not add labels, stars, commentary, or a description of any diagram.
If a region is only a drawing with no writing, skip it.
Output the transcription only.
""".strip()

INK_TRANSCRIBE_PROMPT = """
Transcribe only the handwriting on this page.
The printed text has already been removed. Preserve line breaks and mathematical notation.
Do not add labels, stars, commentary, or a description of any diagram.
Output the transcription only.
""".strip()

# --- new candidate (to be tested in notebook 05) --------------------------------
VERBATIM_PROMPT = """
Transcribe every character on this page exactly as written, including mistakes.
Do NOT correct spelling, grammar, arithmetic, or code. A wrong answer must stay wrong.
Preserve line breaks and mathematical notation.
If you cannot read a word, write [illegible] in its place. If you cannot read a whole
line, write [illegible line]. Never guess.
Output the transcription only.
""".strip()


def image_to_jpeg_b64(image) -> str:
    """PIL image -> base64 JPEG string."""
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=92)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def openai_reader(image, prompt: str = PAGE_TRANSCRIBE_PROMPT, model: str | None = None) -> str:
    """One OpenAI vision call at temperature 0. Needs OPENAI_API_KEY in the environment."""
    import httpx

    key = os.environ.get("OPENAI_API_KEY", "")
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not set; skip the vision cells or set the key.")
    model = model or os.environ.get("OPENAI_VISION_MODEL", "gpt-4o-mini")
    body = {
        "model": model,
        "temperature": 0,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + image_to_jpeg_b64(image)}},
            ],
        }],
    }
    response = httpx.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json=body,
        timeout=120,
    )
    response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"].strip()
