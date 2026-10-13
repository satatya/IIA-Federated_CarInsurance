"""
OCR for number plates, built on RapidOCR (ONNX runtime, models bundled).

Two lessons from measuring this engine shaped the code:

* its text detector splits a plate at the spaces between groups, and the
  default `text_score` of 0.5 silently discards short groups such as "VY";
* recognition alone on a tight plate crop is fast (~17 ms) and accurate.

So known crops (camera captures, where an ANPR localiser has already found the
plate) go straight to recognition, and arbitrary images go through detection
with relaxed thresholds, line grouping, region assembly and then recognition
on each assembled region.
"""
from __future__ import annotations

import threading
import time
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageFilter, ImageOps

from . import plate_text


class OCRUnavailable(RuntimeError):
    """RapidOCR is not installed on this machine."""


_ENGINE = None
_LOCK = threading.Lock()
_BADGE = {"IND", "1ND", "LND", "INO", "IN", "ND"}


def _engine():
    global _ENGINE
    if _ENGINE is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except Exception as exc:                                  # noqa: BLE001
            raise OCRUnavailable(
                "OCR engine not installed. On the mediator laptop run: "
                "pip install rapidocr_onnxruntime   (typed plates still work)") from exc
        _ENGINE = RapidOCR()
    return _ENGINE


def available() -> bool:
    try:
        _engine()
        return True
    except OCRUnavailable:
        return False


def _rgb(img: Image.Image) -> np.ndarray:
    return np.asarray(img.convert("RGB"))


def read_crop(img: Image.Image) -> Tuple[str, float]:
    """Recognition only, on an image that is already a plate crop."""
    eng = _engine()
    with _LOCK:
        eng.use_text_det = False
        try:
            res, _ = eng(_rgb(img), text_score=0.0)
        finally:
            eng.use_text_det = True
    if not res:
        return "", 0.0
    return res[0][1], float(res[0][2])


def _variants(img: Image.Image):
    g = img.convert("L")
    up = ImageOps.autocontrast(g.resize((g.width * 3, g.height * 3), Image.LANCZOS), cutoff=2)
    yield "original", img
    yield "upscaled", up
    yield "sharpened", up.filter(ImageFilter.UnsharpMask(radius=2, percent=180))
    yield "binarised", up.point(lambda v: 255 if v > 128 else 0)


def read_crop_passes(img: Image.Image) -> List[Dict]:
    """Recognition over four enhancement variants of a plate crop."""
    out = []
    for name, v in _variants(img):
        text, conf = read_crop(v)
        norm = plate_text.normalise(text)
        out.append({"pass": name, "text": text, "normalised": norm,
                    "confidence": round(conf, 4), "valid": plate_text.is_valid(norm)})
    return out


def _detect(img: Image.Image):
    eng = _engine()
    with _LOCK:
        res, _ = eng(_rgb(img), box_thresh=0.3, unclip_ratio=1.6, text_score=0.0)
    boxes = []
    for box, text, score in res or []:
        if text.strip().upper() in _BADGE:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        boxes.append({"x0": min(xs), "x1": max(xs), "y0": min(ys), "y1": max(ys),
                      "text": text, "score": float(score)})
    return boxes


def _lines(boxes):
    """Group boxes into text lines by vertical centre."""
    lines = []
    for b in sorted(boxes, key=lambda b: (b["y0"] + b["y1"]) / 2):
        cy = (b["y0"] + b["y1"]) / 2
        h = b["y1"] - b["y0"]
        for line in lines:
            if abs(line["cy"] - cy) < 0.5 * max(h, line["h"]):
                line["boxes"].append(b)
                line["cy"] = (line["cy"] + cy) / 2
                line["h"] = max(line["h"], h)
                break
        else:
            lines.append({"cy": cy, "h": h, "boxes": [b]})
    for line in lines:
        line["boxes"].sort(key=lambda b: b["x0"])
    return lines


def _region(boxes, img, pad=4):
    x0 = max(0, int(min(b["x0"] for b in boxes)) - pad)
    y0 = max(0, int(min(b["y0"] for b in boxes)) - pad)
    x1 = min(img.width, int(max(b["x1"] for b in boxes)) + pad)
    y1 = min(img.height, int(max(b["y1"] for b in boxes)) + pad)
    return (x0, y0, x1, y1)


def _grammar_fit(norm: Optional[str]) -> float:
    if not norm:
        return 0.0
    if plate_text.is_valid(norm):
        return 1.0
    if plate_text.repair(norm):
        return 0.6
    return 0.1 if 8 <= len(norm) <= 11 else 0.0


def read_image(img: Image.Image) -> Dict:
    """
    Read a plate from any image: a camera crop or a photo of a car.

    Returns every OCR pass and the merged, grammar-ranked hypotheses.
    """
    t0 = time.perf_counter()
    passes: List[Dict] = []
    boxes = _detect(img)
    regions = []
    lines = _lines(boxes)
    for i, line in enumerate(lines):
        regions.append(("line", line["boxes"]))
        if i + 1 < len(lines):
            regions.append(("two-line", line["boxes"] + lines[i + 1]["boxes"]))
    best_region, best_score = None, -1.0
    for kind, bxs in regions:
        box = _region(bxs, img)
        crop = img.crop(box)
        if kind == "two-line":
            # stack the two rows side by side so recognition sees one line
            top = [b for b in bxs if b in lines[0]["boxes"]] or bxs
            text = " ".join(b["text"] for b in sorted(bxs, key=lambda b: (b["y0"] > top[0]["y1"], b["x0"])))
            conf = min(b["score"] for b in bxs)
        else:
            text, conf = read_crop(crop)
        norm = plate_text.normalise(text)
        fit = _grammar_fit(norm)
        score = fit + 0.5 * conf
        passes.append({"pass": f"detect:{kind}", "text": text, "normalised": norm,
                       "confidence": round(conf, 4), "valid": plate_text.is_valid(norm),
                       "region": box})
        if score > best_score:
            best_region, best_score = box, score
    if best_region is None:
        best_region = (0, 0, img.width, img.height)
    for p in read_crop_passes(img.crop(best_region)):
        p["pass"] = "region:" + p["pass"]
        passes.append(p)

    readings = [(p["text"], max(p["confidence"], 0.05) * (1.0 + _grammar_fit(p["normalised"])), p["pass"])
                for p in passes if p["normalised"]]
    hyps = plate_text.hypotheses(readings)
    return {"passes": passes, "hypotheses": [h.as_dict() for h in hyps],
            "region": best_region, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1)}


def read_camera_crop(img: Image.Image, crop_box=None) -> Dict:
    """What a roadside ANPR records: the localiser's crop, then OCR passes."""
    crop = img.crop(crop_box) if crop_box else img
    passes = read_crop_passes(crop)
    readings = [(p["text"], max(p["confidence"], 0.05), p["pass"]) for p in passes if p["normalised"]]
    hyps = plate_text.hypotheses(readings)
    return {"passes": passes, "hypotheses": [h.as_dict() for h in hyps]}
