"""
The trained matcher, loaded once and kept in step with the register.

Holds what `python -m matching.train` produced:

- the OCR and typing noisy channels
- the colour model
- the read and record scorers

It answers three questions:

    resolve_read(read)      a camera read (image passes + what the camera saw)
    resolve_text(text, ..)  a plate typed by a person (noise source unknown)
    resolve_record(record)  an agency record whose plate matches nothing

The register is the RTO's, under the global schema. When it changes,
set_registry() applies only the difference to the plate index, so an inserted
vehicle is searchable on the next query without a rebuild.
"""
from __future__ import annotations

import json
import os
import threading
from typing import Dict, Iterable, Optional, Tuple

from . import context, plate_text
from .index import PlateIndex
from .noisy_channel import MixtureChannel, NoisyChannel
from .resolver import (NONE_FEATURES, READ_FEATURES, RECORD_FEATURES, RECORD_NONE,
                       AgencyRecord, Read, RecordResolver, Resolver)
from .scorer import ConditionalLogit

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELS_DIR = os.path.join(HERE, "models")
MODEL_FILES = ("noise_ocr.json", "noise_typing.json", "colour_model.json",
               "scorer_read.json", "scorer_record.json")


class ModelsMissing(RuntimeError):
    pass


def registry_from_rows(rows: Iterable[Dict]) -> Dict[str, Dict]:
    """RTO rows under the global schema -> canonical plate -> particulars."""
    reg = {}
    for r in rows:
        plate = plate_text.normalise(r.get("vehicle_mark"))
        if not plate:
            continue
        make, model = context.parse_vehicle(r.get("model"), make_hint=r.get("make"))
        reg[plate] = {
            "owner": r.get("owner"), "chassis": r.get("chassis"),
            "make": r.get("make"), "model": r.get("model"),
            "make_canonical": make, "model_canonical": model,
            "colour": context.colour_family(r.get("colour")),
            "colour_recorded": r.get("colour"),
            "body_type": r.get("vehicle_category"),
            "raw_mark": r.get("vehicle_mark"), "key": r.get("_key"),
        }
    return reg


class MatchService:
    def __init__(self, models_dir: str = MODELS_DIR):
        missing = [f for f in MODEL_FILES if not os.path.exists(os.path.join(models_dir, f))]
        if missing:
            raise ModelsMissing(
                f"trained models not found ({', '.join(missing)}); run: python -m matching.train")
        self.models_dir = models_dir
        self.ocr = NoisyChannel.load(os.path.join(models_dir, "noise_ocr.json"))
        self.typing = NoisyChannel.load(os.path.join(models_dir, "noise_typing.json"))
        self.mixture = MixtureChannel([self.ocr, self.typing])
        with open(os.path.join(models_dir, "colour_model.json")) as fh:
            self.colour = context.ColourModel.from_json(json.load(fh))
        self.vehicle = None
        vm = os.path.join(models_dir, "vehicle_model.json")
        if os.path.exists(vm):
            with open(vm) as fh:
                self.vehicle = context.VehicleModel.from_json(json.load(fh))
        self.read_scorer = ConditionalLogit.load(os.path.join(models_dir, "scorer_read.json"))
        self.record_scorer = ConditionalLogit.load(os.path.join(models_dir, "scorer_record.json"))
        self.registry: Dict[str, Dict] = {}
        self.index = PlateIndex()
        self.version = 0
        self._lock = threading.RLock()
        self._build()

    def _build(self):
        self.reads = Resolver(self.registry, self.ocr, self.colour, self.read_scorer, index=self.index,
                              vehicle_model=self.vehicle)
        self.typed = Resolver(self.registry, self.mixture, self.colour, self.read_scorer, index=self.index,
                              vehicle_model=self.vehicle)
        # the read resolvers keep their own dict; point them all at one register
        self.reads.registry = self.typed.registry = self.registry
        self.records = RecordResolver(self.registry, self.typing, self.record_scorer, index=self.index)

    # ---- keeping in step with the register --------------------------------
    def set_registry(self, registry: Dict[str, Dict]) -> Dict[str, list]:
        """Apply a new register; returns the plates added, removed and changed."""
        with self._lock:
            old = self.registry
            added = sorted(set(registry) - set(old))
            removed = sorted(set(old) - set(registry))
            changed = sorted(p for p in set(registry) & set(old) if registry[p] != old[p])
            for p in removed:
                old.pop(p, None)
                self.index.remove(p)
            for p in added:
                old[p] = registry[p]
                self.index.add(p)
            for p in changed:
                old[p] = registry[p]
            for resolver in (self.reads, self.typed):
                for p in added + removed + changed:
                    resolver._parsed.pop(p, None)
            self.records.refresh_keys()
            if added or removed or changed:
                self.version += 1
            return {"added": added, "removed": removed, "changed": changed}

    # ---- questions ----------------------------------------------------------
    def resolve_read(self, read: Read, top_n: int = 10) -> Dict:
        with self._lock:
            return self.reads.resolve(read, top_n=top_n)

    def resolve_text(self, text: str, top_n: int = 10, **seen) -> Dict:
        read = Read(texts=[(text, 1.0, "typed")], read_score=0.9, **seen)
        with self._lock:
            return self.typed.resolve(read, top_n=top_n)

    def resolve_record(self, rec: AgencyRecord, top_n: int = 5) -> Dict:
        with self._lock:
            return self.records.resolve(rec, top_n=top_n)

    def candidates_for(self, read: Read):
        with self._lock:
            return self.reads.candidates_for(read)

    def describe(self) -> Dict:
        return {"registry": len(self.registry), "version": self.version,
                "ocr_channel_trained_on": self.ocr.trained_on,
                "typing_channel_trained_on": self.typing.trained_on,
                "bands": {"auto": self.read_scorer.tau_auto, "abstain_if_none": self.read_scorer.tau_none},
                "record_bands": {"auto": self.record_scorer.tau_auto,
                                 "abstain_if_none": self.record_scorer.tau_none}}
