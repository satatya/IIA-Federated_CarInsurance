"""
OCR for number plates, built on RapidOCR (ONNX runtime, models bundled).

Two lessons from measuring this engine shaped the code:

* its text detector splits a plate at the spaces between groups, and the
  default `text_score` of 0.5 silently discards short groups such as "VY";
* recognition alone on a tight plate crop is fast (~17 ms) and accurate;
* its text-direction classifier turns about 2% of upright plate crops upside
  down and reads garbage ("0E6L MXH S010" for DL 05 HXW 7930), so it is off,
  and a 180-degree reading is tried only when no upright reading fits the
  plate grammar.

So known crops (camera captures, where an ANPR localiser has already found the
plate) go straight to recognition, and arbitrary images go through detection
with relaxed thresholds, line grouping, region assembly and then recognition
on each assembled region.
"""
from __future__ import annotations

import itertools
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
        eng = RapidOCR()
        eng.use_angle_cls = False          # plates are upright; see the module notes
        _ENGINE = eng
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
    if not any(p["valid"] for p in out):
        # an upside-down crop: keep the turned reading only if it is a valid plate
        text, conf = read_crop(img.rotate(180))
        norm = plate_text.normalise(text)
        if plate_text.is_valid(norm):
            out.append({"pass": "rotated", "text": text, "normalised": norm,
                        "confidence": round(conf, 4), "valid": True})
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


def _region(boxes, img, pad=4, grow=0.0):
    """Bounding box of `boxes`; `grow` widens it by that fraction of its height
    on each side, because a blurred plate's outer characters are often outside
    the detector's boxes."""
    h = max(b["y1"] for b in boxes) - min(b["y0"] for b in boxes)
    px = pad + int(grow * h)
    x0 = max(0, int(min(b["x0"] for b in boxes)) - px)
    y0 = max(0, int(min(b["y0"] for b in boxes)) - pad)
    x1 = min(img.width, int(max(b["x1"] for b in boxes)) + px)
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


def _plausible_length(norm: Optional[str]) -> float:
    """Indian marks are 8-11 characters; a fragment cannot be a plate."""
    if not norm:
        return 0.0
    return 1.0 if 8 <= len(norm) <= 11 else 0.15


def _read_rows(img: Image.Image, rows) -> Tuple[str, float, List[Tuple[int, int, int, int]]]:
    """
    Recognise each row of a two-row plate separately, then join top to bottom.

    Each row is read from the detector's box and from a widened one, because a
    large font's outer characters fall outside the box (the 9 of "KA 19" on a
    square plate). The pair whose joined reading best fits the plate grammar is
    kept; a widened box that swallows the IND badge loses on grammar.
    """
    reads = []
    for row in rows:
        opts = []
        for grow in (0.0, 0.6):
            box = _region(row, img, grow=grow)
            t, c = read_crop(img.crop(box))
            opts.append((t, c, box))
        reads.append(opts)
    best = None
    for combo in itertools.product(*reads):
        text = " ".join(t for t, _, _ in combo)
        conf = min(c for _, c, _ in combo)
        norm = plate_text.normalise(text)
        score = _grammar_fit(norm) * _plausible_length(norm) + 0.5 * conf
        if best is None or score > best[0]:
            best = (score, text, conf, [b for _, _, b in combo])
    return best[1], best[2], best[3]


def read_image(img: Image.Image) -> Dict:
    """
    Read a plate from any image: a camera crop, a photo of a car, or a
    two-row (square) plate. Returns every OCR pass and the merged,
    grammar-ranked hypotheses. An upside-down photo is read turned round when
    nothing upright fits the plate grammar.
    """
    t0 = time.perf_counter()
    out = _read_image_once(img)
    if not any(p.get("valid") for p in out["passes"]):
        turned = _read_image_once(img.rotate(180, expand=True))
        if any(p.get("valid") for p in turned["passes"]):
            out = turned
            out["layout"] += " (photo was upside down)"
    out["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return out


def _read_image_once(img: Image.Image) -> Dict:
    passes: List[Dict] = []
    lines = _lines(_detect(img))
    candidates = [("whole", None)]        # (kind, rows) where rows is a list of box lists
    for i, line in enumerate(lines):
        candidates.append(("line", [line["boxes"]]))
        candidates.append(("line+", [line["boxes"]]))
        if i + 1 < len(lines):
            candidates.append(("two-row", [line["boxes"], lines[i + 1]["boxes"]]))

    best, best_score = None, -1.0
    for kind, rows in candidates:
        if kind == "whole":
            # a scan of just the plate: the image is its own crop
            box = (0, 0, img.width, img.height)
            text, conf = read_crop(img)
        elif kind in ("line", "line+"):
            box = _region(rows[0], img, grow=0.0 if kind == "line" else 0.6)
            text, conf = read_crop(img.crop(box))
        else:
            text, conf, row_boxes = _read_rows(img, rows)
            box = (min(b[0] for b in row_boxes), min(b[1] for b in row_boxes),
                   max(b[2] for b in row_boxes), max(b[3] for b in row_boxes))
            rows = row_boxes
        norm = plate_text.normalise(text)
        fit = _grammar_fit(norm) * _plausible_length(norm)
        passes.append({"pass": f"detect:{kind}", "text": text, "normalised": norm,
                       "confidence": round(conf, 4), "valid": plate_text.is_valid(norm),
                       "region": box})
        score = fit + 0.5 * conf
        if score > best_score:
            best, best_score = (kind, rows, box), score

    if best is None:                       # nothing detected: treat the image as a crop
        best = ("whole", None, (0, 0, img.width, img.height))
    kind, rows, box = best
    if kind == "two-row":
        # enhancement passes, row by row, over the row boxes that read best
        for name, variant in _variants(img):
            scale = variant.width / img.width
            texts = []
            for rx0, ry0, rx1, ry1 in rows:
                texts.append(read_crop(variant.crop((int(rx0 * scale), int(ry0 * scale),
                                                     int(rx1 * scale), int(ry1 * scale))))[0])
            text = " ".join(texts)
            norm = plate_text.normalise(text)
            passes.append({"pass": "rows:" + name, "text": text, "normalised": norm,
                           "confidence": 0.5, "valid": plate_text.is_valid(norm)})
    else:
        for p in read_crop_passes(img.crop(box)):
            p["pass"] = "region:" + p["pass"]
            passes.append(p)

    readings = [(p["text"],
                 max(p["confidence"], 0.05) * (1.0 + _grammar_fit(p["normalised"]))
                 * _plausible_length(p["normalised"]),
                 p["pass"])
                for p in passes if p["normalised"]]
    hyps = plate_text.hypotheses(readings)
    return {"passes": passes, "hypotheses": [h.as_dict() for h in hyps],
            "region": box, "layout": kind}


def read_camera_crop(img: Image.Image, crop_box=None) -> Dict:
    """What a roadside ANPR records: the localiser's crop, then OCR passes."""
    crop = img.crop(crop_box) if crop_box else img
    passes = read_crop_passes(crop)
    readings = [(p["text"], max(p["confidence"], 0.05), p["pass"]) for p in passes if p["normalised"]]
    hyps = plate_text.hypotheses(readings)
    return {"passes": passes, "hypotheses": [h.as_dict() for h in hyps]}
