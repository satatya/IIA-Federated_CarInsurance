"""
Part B inside the running mediator.

Three jobs:

1. **Keep everything in step with live data.** The instructor inserts,
   deletes and modifies records, some on a teammate's laptop. Before answering,
   ensure_fresh() compares every source's data version. Probes are parallel and
   throttled to once every two seconds. When a version moves:
   - the changed tables are reloaded;
   - the matcher's plate index is updated by the difference;
   - Part A's linkage index is rebuilt.

   Nobody restarts anything.
2. **Answer matching questions:**
   - a noisy plate, typed or in an image, gives the vehicles it may be;
   - a vehicle gives the reads and records that may name it.
3. **Run the cleansing engine.**

Two locks are involved. This module never calls back into Part A while
holding the engine's lock, so the two cannot deadlock.
"""
from __future__ import annotations

import base64
import io
import json
import os
import subprocess
import threading
import time
from datetime import datetime
from typing import Callable, Dict, List, Optional

import catalog
from matching import context, ocr, plate_text
from matching.resolver import Read
from matching.service import MatchService, ModelsMissing
from source_gateway import SourceGateway, SourceUnavailable

HERE = os.path.dirname(os.path.abspath(__file__))
FRAMES = os.path.join(HERE, "frames")
MODELS = os.path.join(HERE, "models")
FRESH_EVERY = float(os.environ.get("PARTB_FRESH_EVERY", "2.0"))


class PartB:
    def __init__(self, mapping: Dict, db_dir: str = HERE,
                 on_change: Optional[Callable[[List[str]], None]] = None):
        from cleansing.audit import AuditLog
        from cleansing.engine import CleansingEngine
        self.db_dir = db_dir
        self.gateway = SourceGateway(mapping, db_dir)
        self.audit = AuditLog(os.path.join(db_dir, "cleansing.db"))
        self.on_change = on_change
        self.error = None
        try:
            self.service = MatchService()
        except ModelsMissing as exc:
            self.service, self.error = None, str(exc)
        self.engine = CleansingEngine(self.gateway, self.service, self.audit) if self.service else None
        self._seen_versions: Dict[str, str] = {}
        self._last_check = 0.0
        self._fresh_lock = threading.Lock()
        self.last_change: Optional[Dict] = None
        self.warming = False
        # How many requests someone is waiting on right now (set by main.py); the
        # warm-up steps aside for them.
        self.foreground: Callable[[], int] = lambda: 0

    @property
    def ready(self) -> bool:
        return self.engine is not None

    # ------------------------------------------------------------------
    # Freshness
    # ------------------------------------------------------------------
    def _warm_loaded(self) -> bool:
        """The warm-up has loaded every source and is now resolving the camera reads.
        A freshness check then would wait for that whole scan; the data it would
        load was loaded a moment ago."""
        return self.warming and "rto" in self.engine.versions

    def ensure_fresh(self, force: bool = False) -> Dict:
        if not self.ready:
            return {}
        now = time.monotonic()
        if not force and (now - self._last_check < FRESH_EVERY or self._warm_loaded()):
            return {}
        with self._fresh_lock:
            if not force and (time.monotonic() - self._last_check < FRESH_EVERY or self._warm_loaded()):
                return {}
            changed = self.engine.refresh()
            self._last_check = time.monotonic()
            current = dict(self.engine.versions)
            moved = sorted(s for s, v in current.items() if self._seen_versions.get(s) != v)
            first = not self._seen_versions
            self._seen_versions = current
        if moved and not first:
            self.last_change = {"at": datetime.now().isoformat(timespec="seconds"), "sources": moved,
                                "detail": changed}
            if self.on_change:
                self.on_change(moved)              # outside the engine's lock, by design
        return changed

    def warm_up(self):
        """Resolve every camera read once in the background, so the first scan is instant."""
        if not self.ready:
            return

        self.warming = True                 # before the thread starts: callers check it at once

        def pace():
            # Resolving 2043 reads is pure Python and holds the interpreter lock, so
            # a page requested meanwhile (the Dashboard, a Phase 3 question) ran up
            # to 30 times slower and waited for the whole warm-up. While one is
            # being served, the warm-up pauses briefly before each read.
            if self.foreground() > 0:
                time.sleep(0.02)

        def run():
            try:
                self.ensure_fresh(force=True)
                self.engine.pace = pace
                self.engine.scan()
            except Exception as exc:                            # noqa: BLE001
                print(f"  Part B warm-up failed: {exc}")
            finally:
                self.engine.pace = None
                self.warming = False
        threading.Thread(target=run, name="partb-warmup", daemon=True).start()

    def status(self) -> Dict:
        out = {"ready": self.ready, "error": self.error, "warming": self.warming,
               "ocr_available": ocr.available(), "last_change": self.last_change,
               "placement": [self.gateway.placement(s) for s in ("rto", "insurance", "police", "camera", "mot")
                             if self.gateway.table(s)]}
        if self.ready:
            out["matcher"] = self.service.describe()
            out["versions"] = dict(self.engine.versions)
            out["unavailable"] = dict(self.engine.unavailable)
            out["last_scan"] = (self.engine.last or {}).get("summary")
            out["audit"] = self.audit.counts()
        return out

    # ------------------------------------------------------------------
    # Matching (rubric 1)
    # ------------------------------------------------------------------
    def _decorate(self, res: Dict) -> Dict:
        """Add each candidate's register particulars and sighting count."""
        attribution = self.engine.attribution if self.engine else {}
        for c in res.get("candidates", []):
            v = self.service.registry.get(c["plate"], {})
            c["registered"] = {"make": v.get("make_canonical") or v.get("make"),
                               "model": v.get("model_canonical") or v.get("model"),
                               "colour": v.get("colour"), "colour_recorded": v.get("colour_recorded"),
                               "body_type": v.get("body_type"), "owner": v.get("owner"),
                               "raw_mark": v.get("raw_mark")}
            c["sightings"] = len(attribution.get(c["plate"], []))
        return res

    def match_plate(self, text: str, colour=None, make=None, model=None, vtype=None, top_n: int = 10) -> Dict:
        self.ensure_fresh()
        seen = {"seen_colour": colour or None, "seen_make": make or None, "seen_model": model or None,
                "seen_type": vtype or None}
        res = self.service.resolve_text(text, top_n=top_n, **seen)
        norm = plate_text.normalise(text)
        return self._decorate({"query": text, "normalised": norm, "valid": plate_text.is_valid(norm),
                               "registered_exactly": norm in self.service.registry,
                               "channel": self.service.mixture.name, "context_given": {k: v for k, v in seen.items() if v},
                               **res})

    @staticmethod
    def _readings(passes: List[Dict]):
        out = []
        for p in passes:
            norm = p.get("normalised") or plate_text.normalise(p.get("text"))
            if not norm:
                continue
            w = max(float(p.get("confidence") or 0), 0.05) * (1.0 + ocr._grammar_fit(norm)) * ocr._plausible_length(norm)
            out.append((p["text"], w, p["pass"]))
        return out

    def read_image(self, image_b64: str) -> Dict:
        raw = image_b64.split(",", 1)[1] if image_b64.startswith("data:") else image_b64
        img = Image_open(base64.b64decode(raw))
        return ocr.read_image(img), img

    def match_image(self, image_b64: str, colour=None, make=None, model=None, vtype=None, top_n: int = 10) -> Dict:
        self.ensure_fresh()
        read_out, _ = self.read_image(image_b64)
        read = Read(texts=self._readings(read_out["passes"]), seen_colour=colour or None, seen_make=make or None,
                    seen_model=model or None, seen_type=vtype or None,
                    read_score=max([p.get("confidence") or 0 for p in read_out["passes"]] or [0.5]))
        res = self.service.resolve_read(read, top_n=top_n)
        return self._decorate({"ocr": {k: read_out[k] for k in ("passes", "region", "layout", "elapsed_ms")},
                               "context_given": {k: v for k, v in (("colour", colour), ("make", make),
                                                                    ("model", model), ("type", vtype)) if v},
                               **res})

    def reads_for_vehicle(self, plate: str) -> Dict:
        self.ensure_fresh()
        reads = self.engine.reads_for_vehicle(plate)
        norm = plate_text.normalise(plate)
        v = self.service.registry.get(norm)
        return {"plate": norm, "registered": bool(v),
                "vehicle": self._decorate({"candidates": [{"plate": norm}]})["candidates"][0]["registered"] if v else None,
                "exact": [r for r in reads if r["exact"]],
                "approximate": [r for r in reads if not r["exact"]],
                "note": "Approximate reads were recorded under another plate string; the probability is the "
                        "matcher's that this vehicle produced the read."}

    def records_for_vehicle(self, plate: str) -> Dict:
        self.ensure_fresh()
        return {"plate": plate_text.normalise(plate), "records": self.engine.records_for_vehicle(plate)}

    def probable_sightings(self, mark: str, min_p: float = 0.5) -> List[Dict]:
        """For Part A's vehicle view: reads filed under another string that are this vehicle."""
        if not self.ready or not mark:
            return []
        try:
            reads = self.engine.reads_for_vehicle(mark, min_p=min_p)
        except Exception:                                           # noqa: BLE001
            return []
        return [r for r in reads if not r["exact"] and r["probability"] >= min_p]

    def suggest(self, query: str) -> Optional[Dict]:
        """For a Part A query on a plate no register holds: the vehicles it may be.

        If cameras recorded this string, the read itself is the better evidence:
        its OCR passes and what the camera saw, not just the typed letters."""
        if not self.ready:
            return None
        mark = plate_text.normalise(query)
        rows = [r for r in self.engine.tables.get("camera", [])
                if mark and plate_text.normalise(r.get("vehicle_mark")) == mark]
        if rows:
            res = self._decorate(dict(self.engine.resolution(rows[0])["res"]))
            res["from_read"] = rows[0]["_key"]
        else:
            res = self.match_plate(query, top_n=5)
        return {"decision": res["decision"], "best": res["best"], "none_probability": res["none_probability"],
                "from_read": res.get("from_read"),
                "candidates": [{"plate": c["plate"], "probability": c["probability"],
                                "registered": c["registered"]} for c in res["candidates"][:5]]}

    def unresolved_guess(self, mark: str) -> Optional[Dict]:
        """For Part A's unresolved list: what the matcher makes of an orphan mark's reads."""
        if not self.ready:
            return None
        rows = [r for r in self.engine.tables.get("camera", [])
                if plate_text.normalise(r.get("vehicle_mark")) == mark]
        if not rows:
            return None
        e = self.engine.resolution(rows[0])
        res = e["res"]
        top = res["candidates"][0] if res["candidates"] else None
        return {"decision": res["decision"], "best": res["best"], "none_probability": res["none_probability"],
                "top": {"plate": top["plate"], "probability": top["probability"]} if top else None,
                "status": rows[0].get("quality_status")}

    # ------------------------------------------------------------------
    # Camera reads: insert, list, modify, delete (the instructor's live checks)
    # ------------------------------------------------------------------
    def _camera_cols(self) -> Dict[str, str]:
        return self.gateway.attributes("camera")

    def camera_reads(self, limit: int = 50, query: str = "") -> List[Dict]:
        self.ensure_fresh()
        rows = list(self.engine.tables.get("camera", []))
        q = plate_text.normalise(query) if query else None
        if q:
            rows = [r for r in rows if q in (plate_text.normalise(r.get("vehicle_mark")) or "")
                    or q in (plate_text.normalise(r.get("raw_ocr_text")) or "")]
        rows.sort(key=lambda r: -int(r["_key"]) if str(r["_key"]).isdigit() else 0)
        return [{k: v for k, v in r.items() if k not in ("_row", "ocr_evidence")} for r in rows[:limit]]

    def camera_read(self, read_id) -> Optional[Dict]:
        self.ensure_fresh()
        for r in self.engine.tables.get("camera", []):
            if str(r["_key"]) == str(read_id):
                return {k: v for k, v in r.items() if k != "_row"}
        return None

    def insert_camera_read(self, text: Optional[str] = None, image_b64: Optional[str] = None,
                           place: Optional[str] = None, colour=None, make=None, model=None, vtype=None,
                           when: Optional[str] = None) -> Dict:
        if not (text or image_b64):
            raise ValueError("give the plate as text or as an image")
        cols = self._camera_cols()
        rows = self.gateway.rows("camera")
        pk = self.gateway.primary_key("camera")
        next_id = 1 + max([int(r[pk]) for r in rows if str(r.get(pk)).isdigit()] or [0])
        values = {"sighting_id": next_id, "sighting_place": place or "Manual entry",
                  "sighting_time": when or datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f"),
                  "colour": (colour or "UNKNOWN").upper(), "make": make or "UNKNOWN",
                  "model": model or "UNKNOWN", "vehicle_category": vtype or "UNKNOWN",
                  "quality_status": "as_recorded"}
        if image_b64:
            read_out, img = self.read_image(image_b64)
            os.makedirs(FRAMES, exist_ok=True)
            name = f"U{next_id:06d}.jpg"
            img.convert("RGB").save(os.path.join(FRAMES, name), "JPEG", quality=88)
            passes = read_out["passes"]
            best = read_out["hypotheses"][0]["mark"] if read_out["hypotheses"] else ""
            first = next((p for p in passes if p.get("text")), {"text": "", "confidence": 0.0})
            values.update({"vehicle_mark": best, "raw_ocr_text": first["text"],
                           "read_quality": round(float(first.get("confidence") or 0), 3),
                           "sighting_image": f"frames/{name}",
                           "ocr_evidence": json.dumps({"crop": read_out.get("region"),
                                                       "passes": [{k: p.get(k) for k in ("pass", "text", "confidence")}
                                                                  for p in passes]})})
        else:
            values.update({"vehicle_mark": plate_text.normalise(text) or text, "raw_ocr_text": text,
                           "read_quality": 0.5, "sighting_image": None, "ocr_evidence": None})
        row = {cols[a]: v for a, v in values.items() if a in cols}
        if pk not in row:
            row[pk] = next_id
        n = self.gateway.insert_row("camera", row)
        self.ensure_fresh(force=True)
        return {"ok": n == 1, "read_id": next_id, "recorded": values["vehicle_mark"],
                "frame": values.get("sighting_image")}

    def update_camera_read(self, read_id, fields: Dict) -> Dict:
        cols = self._camera_cols()
        rows = {str(r["_key"]): r for r in self.gateway.global_rows("camera")}
        r = rows.get(str(read_id))
        if r is None:
            return {"ok": False, "error": f"no camera read {read_id}"}
        changes = [{"column": cols[a], "old": r.get(a), "new": v} for a, v in fields.items()
                   if a in cols and a != "sighting_id" and r.get(a) != v]
        if not changes:
            return {"ok": True, "changed": 0}
        n = self.gateway.update_values("camera", r["_key"], changes)
        self.ensure_fresh(force=True)
        return {"ok": n == 1, "changed": len(changes)}

    def delete_camera_read(self, read_id) -> Dict:
        key = int(read_id) if str(read_id).isdigit() else read_id
        n = self.gateway.delete_row("camera", key)
        self.ensure_fresh(force=True)
        return {"ok": n == 1}

    # ------------------------------------------------------------------
    # Evidence for the "why this algorithm" and "vibe coding" pages
    # ------------------------------------------------------------------
    @staticmethod
    def evaluation() -> Dict:
        out = {}
        for name, key in (("eval_report.json", "matcher"), ("cleansing_eval.json", "cleansing")):
            path = os.path.join(MODELS, name)
            if os.path.exists(path):
                with open(path) as fh:
                    out[key] = json.load(fh)
        return out

    @staticmethod
    def vibe() -> Dict:
        """
        The vibe-coding record: each prompt, the code as generated, the reviewed
        commits (from vibe/manifest.json), and a live diff of every generated
        snapshot against the file as it stands now.
        """
        import difflib
        root = os.path.dirname(HERE)
        manifest = os.path.join(root, "vibe", "manifest.json")
        if not os.path.exists(manifest):
            return {"error": "vibe/manifest.json not found; run: python vibe/tools/export_manifest.py"}
        with open(manifest, encoding="utf-8") as fh:
            data = json.load(fh)
        for step in data.get("steps", []):
            snap = step.get("snapshot") or {}
            diffs = []
            for rel in snap.get("files", []):
                gen_path = os.path.join(root, snap["folder"], rel)
                cur_path = os.path.join(root, rel)
                try:
                    with open(gen_path, encoding="utf-8") as fh:
                        gen = fh.read().splitlines()
                except (OSError, UnicodeDecodeError):
                    continue
                cur = []
                if os.path.exists(cur_path):
                    with open(cur_path, encoding="utf-8", errors="replace") as fh:
                        cur = fh.read().splitlines()
                diff = list(difflib.unified_diff(gen, cur, f"generated/{rel}", f"current/{rel}", lineterm="", n=2))
                diffs.append({"file": rel, "generated_lines": len(gen), "current_lines": len(cur),
                              "added": sum(1 for l in diff if l.startswith("+") and not l.startswith("+++")),
                              "removed": sum(1 for l in diff if l.startswith("-") and not l.startswith("---")),
                              "generated": "\n".join(gen), "diff": "\n".join(diff[:600]),
                              "unchanged": not diff})
            step["files"] = diffs
        return data

    @staticmethod
    def catalog() -> Dict:
        from data_generator import GANTRIES
        return {"makes": sorted({m[0] for m in catalog.MODELS}),
                "models": sorted({f"{m[0]}|{m[1]}" for m in catalog.MODELS}),
                "colours": list(catalog.COLOURS), "types": sorted({m[2] for m in catalog.MODELS}),
                "gantries": sorted(GANTRIES)}


def Image_open(data: bytes):
    from PIL import Image
    img = Image.open(io.BytesIO(data))
    img.load()
    return img
