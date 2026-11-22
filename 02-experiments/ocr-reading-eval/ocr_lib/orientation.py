"""Rotate a page image upright.

Standalone version of manu-script engine/orientation.py (the original reads app settings).
The original reads the rotation from settings and a per-book list; here the caller
passes the angle, so a notebook can try 0/90/180/270 and measure which one reads best.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image


def load_upright(image_path: str | Path, degrees: int = 0) -> Image.Image:
    """Open an image and rotate it by `degrees` (counter-clockwise, PIL convention)."""
    image = Image.open(image_path).convert("RGB")
    if degrees % 360 == 0:
        return image
    return image.rotate(degrees, expand=True)
