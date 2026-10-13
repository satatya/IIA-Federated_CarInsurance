"""
Render Indian HSRP-style number plates as roadside camera captures.

Used twice: by the data generator, to give every camera read a real image whose
OCR output is the recorded plate, and by the demo, to produce test scans of any
vehicle on request. Rendering is deterministic for a seed, so a build is
reproducible on any laptop (the font ships with the code).
"""
from __future__ import annotations

import io
import os
import random
from typing import Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from .plate_text import parse

HERE = os.path.dirname(os.path.abspath(__file__))
FONT_PATH = os.path.join(HERE, "..", "assets", "fonts", "DejaVuSans-Bold.ttf")

QUALITIES = ("clean", "good", "fair", "poor", "bad")

_W, _H = 560, 124


def _font(size):
    return ImageFont.truetype(FONT_PATH, size)


def _base_plate(mark: str):
    """A clean plate and the box the plate localiser would crop."""
    img = Image.new("RGB", (_W, _H), (245, 245, 240))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([3, 3, _W - 4, _H - 4], radius=10, outline=(20, 20, 20), width=4)
    d.rectangle([8, 8, 52, _H - 9], fill=(30, 60, 160))                # IND strip
    d.ellipse([18, 16, 42, 40], outline=(200, 200, 230), width=2)       # hologram
    d.text((14, _H - 34), "IND", font=_font(16), fill=(255, 255, 255))
    parts = parse(mark)
    text = " ".join(parts) if parts else mark
    size = 76
    while True:
        f = _font(size)
        l, t, r, b = d.textbbox((0, 0), text, font=f)
        if r - l <= _W - 92 and b - t <= _H - 36:
            break
        size -= 2
    x = 62 + (_W - 70 - (r - l)) / 2 - l
    y = (_H - (b - t)) / 2 - t
    d.text((x, y), text, font=f, fill=(15, 15, 15))
    crop = (int(_W * 0.10), int(_H * 0.06), int(_W * 0.985), int(_H * 0.94))
    return img, crop


def render_plate(mark: str, quality: str = "good", seed: int = 0) -> Tuple[Image.Image, Tuple[int, int, int, int]]:
    """
    A camera capture of `mark` at the given quality, and the text-region box.

    The box is returned in the coordinates of the returned image, so callers
    can crop exactly what an ANPR localiser would have passed to the OCR.
    """
    if quality not in QUALITIES:
        raise ValueError(f"quality must be one of {QUALITIES}")
    rng = random.Random(seed)
    npr = np.random.default_rng(seed)
    img, crop = _base_plate(mark)
    if quality == "clean":
        return img, crop

    level = {"good": 1, "fair": 2, "poor": 3, "bad": 3}[quality]

    if quality == "bad":
        # a smudge or a tow-hook bar over part of one character
        d = ImageDraw.Draw(img)
        x0, y0, x1, y1 = crop
        cx = rng.randint(x0 + 40, x1 - 20)
        if rng.random() < 0.5:
            d.rectangle([cx, y0 + 6, cx + rng.randint(6, 12), y1 - 6], fill=(60, 55, 50))
        else:
            r = rng.randint(10, 16)
            cy = rng.randint(y0 + 20, y1 - 20)
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(95, 80, 60))

    angle = rng.uniform(-2.5, 2.5) * level
    img = img.rotate(angle, resample=Image.BICUBIC, expand=False, fillcolor=(90, 90, 90))
    blur = rng.uniform(0.4, 0.9) * level
    img = img.filter(ImageFilter.GaussianBlur(blur))
    if quality == "bad":
        # Horizontal motion blur. PIL's Kernel filter only accepts 3x3 and 5x5,
        # so average k horizontally shifted copies instead.
        k = rng.choice([5, 7, 9])
        a = np.asarray(img).astype(np.float32)
        pad = np.pad(a, ((0, 0), (k // 2, k // 2), (0, 0)), mode="edge")
        a = sum(pad[:, i:i + a.shape[1]] for i in range(k)) / k
        img = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
    contrast = {1: rng.uniform(0.8, 1.0), 2: rng.uniform(0.65, 0.9), 3: rng.uniform(0.45, 0.7)}[level]
    img = ImageEnhance.Contrast(img).enhance(contrast)
    if level == 3:
        img = ImageEnhance.Brightness(img).enhance(rng.uniform(0.55, 0.8))
    scale = {1: rng.uniform(0.55, 0.8), 2: rng.uniform(0.42, 0.6), 3: rng.uniform(0.3, 0.45)}[level]
    w, h = int(img.width * scale), int(img.height * scale)
    img = img.resize((w, h), Image.BILINEAR)
    crop = tuple(int(c * scale) for c in crop)
    arr = np.asarray(img).astype(np.float32)
    arr += npr.normal(0, 5 * level, arr.shape)
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    if level == 3:
        d = ImageDraw.Draw(img)
        for _ in range(rng.randint(1, 4)):
            x, y = rng.randint(crop[0], crop[2]), rng.randint(crop[1], crop[3])
            r = rng.randint(1, 3)
            d.ellipse([x - r, y - r, x + r, y + r], fill=(70, 60, 50))
    return img, crop


def to_jpeg_bytes(img: Image.Image, quality: int = 82) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def degrade_photo(img: Image.Image, seed: int = 0) -> Image.Image:
    """Make an uploaded test photo look like a worse capture (for rehearsal)."""
    rng = random.Random(seed)
    img = img.rotate(rng.uniform(-6, 6), resample=Image.BICUBIC, expand=True, fillcolor=(80, 80, 80))
    img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.8, 1.6)))
    return ImageEnhance.Contrast(img).enhance(rng.uniform(0.6, 0.85))
