"""
Render + OCR many plate captures, in parallel worker processes.

Each job is rendered, saved as JPEG (what the camera stores), decoded again,
cropped where the plate localiser would crop, and read by the OCR. Reading the
decoded JPEG matters: a later re-read of the stored frame then sees exactly
what the recorded text was produced from.
"""
from __future__ import annotations

import io
import os
from multiprocessing import get_context
from typing import Dict, List

from PIL import Image

_FRAMES_DIR = None


def _init(frames_dir):
    global _FRAMES_DIR
    _FRAMES_DIR = frames_dir
    from . import ocr
    ocr._engine()                      # load the ONNX models once per worker


def _one(job: Dict) -> Dict:
    from . import ocr, plate_render
    img, crop = plate_render.render_plate(job["text"], job["quality"], seed=job["seed"])
    data = plate_render.to_jpeg_bytes(img)
    if _FRAMES_DIR and job.get("frame"):
        with open(os.path.join(_FRAMES_DIR, job["frame"]), "wb") as fh:
            fh.write(data)
    stored = Image.open(io.BytesIO(data)).convert("RGB")
    passes = ocr.read_crop_passes(stored.crop(crop))
    first = passes[0]                  # the camera records its plain single pass
    return {"id": job["id"], "text": first["text"], "confidence": first["confidence"],
            "frame": job.get("frame"),
            "passes": {"crop": list(crop),
                       "passes": [{"pass": p["pass"], "text": p["text"],
                                   "confidence": p["confidence"]} for p in passes]}}


def run(jobs: List[Dict], frames_dir=None, workers: int = 2) -> Dict[int, Dict]:
    if frames_dir:
        os.makedirs(frames_dir, exist_ok=True)
    if workers <= 1:
        _init(frames_dir)
        return {r["id"]: r for r in map(_one, jobs)}
    ctx = get_context("spawn")
    with ctx.Pool(workers, initializer=_init, initargs=(frames_dir,)) as pool:
        return {r["id"]: r for r in pool.imap_unordered(_one, jobs, chunksize=16)}
