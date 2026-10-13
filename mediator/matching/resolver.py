"""
Resolve a noisy plate read to the registered vehicles that may have produced it.

Pipeline for one read (lecture p68): hypotheses from the OCR passes ->
candidates from the plate index -> features (plate evidence + context) ->
conditional-logit probabilities over the candidates and "none of these" ->
a decision band. Everything returned carries its evidence, so the UI can show
*why* a vehicle was proposed, not just that it was.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

import plate as plate_util
from . import context, plate_text
from .index import PlateIndex
from .measures import ed_similarity, jaccard, qgrams
from .noisy_channel import NoisyChannel
from .scorer import BAND_ABSTAIN, BAND_AUTO, BAND_REVIEW, ConditionalLogit, decide

READ_FEATURES = ["plate_ll", "lev_sim", "tfidf_cos", "jaccard2", "exact", "lookalike",
                 "colour_llr", "model_ev", "type_ev"]
NONE_FEATURES = ["const", "best_plate_ll", "top_valid", "ocr_conf", "self_gap", "best_ctx",
                 "self_support", "gap_x_support", "gap_x_conf"]

# The none option needs to know how well the read explains *itself*. A
# confident, grammar-valid read of a plate nobody registered is explained
# best by "an unregistered vehicle with exactly this plate", and the gap
# between that and the best registered vehicle grows with every edit the
# registered plate would need. Measured on the rebuilt data, without this
# feature two clear reads of an unregistered DL9P0859 were attributed to
# DL96P0819, two unlikely edits away, carried by a linear extrapolation of
# best_plate_ll alone.
SELF_GAP_CAP = 20.0


@dataclass
class Read:
    """One observation of a plate: OCR passes and what the camera saw."""
    texts: List[Tuple[str, float, str]] = field(default_factory=list)   # (text, weight, pass)
    seen_colour: Optional[str] = None
    seen_make: Optional[str] = None
    seen_model: Optional[str] = None
    seen_type: Optional[str] = None
    read_score: Optional[float] = None
    gantry: Optional[str] = None
    when: Optional[str] = None
    read_id: Optional[int] = None

    @classmethod
    def from_camera_row(cls, row: Dict, use_passes: bool = True) -> "Read":
        """Build from a camera record (raw OCR, recorded plate, OCR passes)."""
        texts = []
        passes = row.get("ocr_passes")
        if use_passes and passes:
            try:
                data = json.loads(passes) if isinstance(passes, str) else passes
                for p in data.get("passes", []):
                    if p.get("text"):
                        texts.append((p["text"], max(float(p.get("confidence") or 0), 0.05), p["pass"]))
            except (ValueError, TypeError, AttributeError):
                pass
        raw = row.get("ocr_text")
        if raw and not texts:
            texts.append((raw, max(float(row.get("read_score") or 0.5), 0.05), "recorded-ocr"))
        rec = row.get("observed_mark")
        if rec and not texts:
            texts.append((rec, 0.5, "recorded"))
        return cls(texts=texts, seen_colour=row.get("seen_colour"), seen_make=row.get("seen_make"),
                   seen_model=row.get("seen_model"), seen_type=row.get("seen_type"),
                   read_score=row.get("read_score"), gantry=row.get("gantry_location"),
                   when=str(row.get("observed_on")) if row.get("observed_on") else None,
                   read_id=row.get("read_id"))

    @classmethod
    def from_text(cls, text: str, **context_kw) -> "Read":
        return cls(texts=[(text, 1.0, "typed")], **context_kw)


def _logsumexp(xs: Sequence[float]) -> float:
    m = max(xs)
    return m + math.log(sum(math.exp(x - m) for x in xs))


class Resolver:
    def __init__(self, registry: Dict[str, Dict], channel: NoisyChannel,
                 colour_model: context.ColourModel, scorer: ConditionalLogit,
                 index: Optional[PlateIndex] = None,
                 vehicle_model: Optional[context.VehicleModel] = None):
        self.registry = dict(registry)
        self.channel = channel
        self.colour_model = colour_model
        self.vehicle_model = vehicle_model
        self.scorer = scorer
        self.index = index if index is not None else PlateIndex(self.registry)
        self._parsed = {}

    # -- live maintenance --------------------------------------------------
    def add_vehicle(self, plate: str, vehicle: Dict):
        self.registry[plate] = vehicle
        self._parsed.pop(plate, None)
        self.index.add(plate)

    def remove_vehicle(self, plate: str):
        self.registry.pop(plate, None)
        self._parsed.pop(plate, None)
        self.index.remove(plate)

    def update_vehicle(self, plate: str, vehicle: Dict):
        self.registry[plate] = vehicle
        self._parsed.pop(plate, None)

    def _vehicle_mm(self, plate):
        if plate not in self._parsed:
            v = self.registry.get(plate, {})
            self._parsed[plate] = context.parse_vehicle(v.get("model"), make_hint=v.get("make"))
        return self._parsed[plate]

    # -- pieces --------------------------------------------------------------
    @staticmethod
    def hypotheses(read: Read):
        hyps = plate_text.hypotheses(read.texts)
        total = sum(h.weight for h in hyps) or 1.0
        for h in hyps:
            h.weight = h.weight / total
        return hyps

    def _features(self, read: Read, hyps, plate: str, seen_mm) -> Tuple[np.ndarray, Dict]:
        v = self.registry[plate]
        costs = [(h, self.channel.cost(h.mark, plate)) for h in hyps]
        plate_ll = _logsumexp([math.log(max(h.weight, 1e-9)) - c for h, c in costs])
        top = hyps[0].mark
        lev = ed_similarity(top, plate)
        cos = self.index.cosine(top, plate)
        jac = jaccard(qgrams(top), qgrams(plate))
        exact = float(any(h.mark == plate for h in hyps))
        look = float(any(plate_util.confusable_key(h.mark) == plate_util.confusable_key(plate)
                         for h in hyps))
        colour_llr = self.colour_model.log_likelihood(read.seen_colour, v.get("colour"))
        agree = context.model_agreement(seen_mm, self._vehicle_mm(plate))
        t_agree = context.type_agreement(read.seen_type, v.get("body_type"))
        if self.vehicle_model is not None:
            # learned likelihood ratios: how often the camera reports this for the same vehicle vs another
            model_ev = self.vehicle_model.model_evidence(seen_mm, self._vehicle_mm(plate))
            type_ev = self.vehicle_model.type_evidence(read.seen_type, v.get("body_type"))
        else:
            model_ev = 0.0 if agree is None else agree - 0.4
            type_ev = 0.0 if t_agree is None else t_agree - 0.5
        f = np.array([plate_ll, lev, cos, jac, exact, look, colour_llr, model_ev, type_ev])
        best_h = min(costs, key=lambda hc: hc[1])[0]
        evidence = {
            "plate": {"reading": best_h.mark, "ops": self.channel.explain(best_h.mark, plate),
                      "levenshtein_similarity": round(lev, 3), "tfidf_cosine": round(cos, 3)},
            "colour": _agree_text(read.seen_colour, v.get("colour"), colour_llr),
            "model": _model_text(seen_mm, self._vehicle_mm(plate), agree),
            "type": _agree_text(read.seen_type, v.get("body_type"), t_agree, kind="type"),
        }
        return f, evidence

    def self_ll(self, hyps) -> Optional[float]:
        """log P(read | the true plate is one of the valid readings itself)."""
        terms = [math.log(max(h.weight, 1e-9)) - self.channel.cost(h.mark, h.mark)
                 for h in hyps if plate_text.is_valid(h.mark)]
        return _logsumexp(terms) if terms else None

    def none_features(self, hyps, best_ll: float, read: Read, best_ctx: float = 0.0) -> np.ndarray:
        valid = float(bool(hyps) and plate_text.is_valid(hyps[0].mark))
        conf = float(read.read_score) if read.read_score is not None else 0.5
        own = self.self_ll(hyps)
        gap = 0.0 if own is None else float(np.clip(own - best_ll, 0.0, SELF_GAP_CAP))
        # how many independent looks at the image agree on the best valid reading:
        # four passes all reading an unregistered plate is evidence the plate is real
        n_passes = max(len({p for _, _, p in read.texts}), 1)
        best_valid = next((h for h in hyps if plate_text.is_valid(h.mark)), None)
        support = min(len(set(best_valid.passes)) / n_passes, 1.0) if best_valid else 0.0
        return np.array([1.0, best_ll, valid, conf, gap, best_ctx, support, gap * support, gap * conf])

    # -- main entry ----------------------------------------------------------
    def candidates_for(self, read: Read):
        hyps = self.hypotheses(read)
        if not hyps:
            return hyps, {}, {"candidates": 0, "registry": len(self.index), "per_channel": {}}
        queries = [h.mark for h in hyps]
        cands, stats = self.index.candidates(queries)
        return hyps, cands, stats

    def featurise(self, read: Read):
        """(hyps, plates, F, g, evidence, stats) -- shared by training and resolve()."""
        hyps, cands, stats = self.candidates_for(read)
        seen_mm = context.parse_vehicle(read.seen_model, make_hint=read.seen_make)
        plates, rows, evidence = [], [], {}
        for plate in cands:
            if plate not in self.registry:
                continue
            f, ev = self._features(read, hyps, plate, seen_mm)
            plates.append(plate)
            rows.append(f)
            evidence[plate] = ev
        F = np.vstack(rows) if rows else np.zeros((0, len(READ_FEATURES)))
        if len(F):
            b = int(np.argmax(F[:, 0]))
            best_ll = float(F[b, 0])
            best_ctx = float(F[b, 6] + F[b, 7] + F[b, 8])      # colour, model and type evidence
        else:
            best_ll, best_ctx = -30.0, 0.0
        g = self.none_features(hyps, best_ll, read, best_ctx)
        return hyps, plates, F, g, evidence, (cands, stats)

    def resolve(self, read: Read, top_n: int = 10) -> Dict:
        hyps, plates, F, g, evidence, (cands, stats) = self.featurise(read)
        p = self.scorer.probabilities(F, g)
        order = sorted(range(len(plates)), key=lambda i: -p[i])
        p_none = float(p[-1])
        out = []
        for rank, i in enumerate(order[:top_n], start=1):
            plate = plates[i]
            v = self.registry[plate]
            out.append({
                "plate": plate, "rank": rank, "probability": round(float(p[i]), 4),
                "channels": sorted(cands.get(plate, ())),
                "vehicle": {k: v.get(k) for k in ("make", "model", "colour", "body_type", "owner")},
                "features": {n: round(float(x), 4) for n, x in zip(READ_FEATURES, F[i])},
                "evidence": evidence[plate],
            })
        i_top, p_top, p_none, band = self.scorer.decide_probs(p)
        best = out[0] if out else None
        return {
            "hypotheses": [h.as_dict() for h in hyps],
            "candidates": out,
            "none_probability": round(p_none, 4),
            "best": best["plate"] if (best and band == BAND_AUTO) else None,
            "best_probability": round(p_top, 4),
            "decision": band,
            "bands": {"auto": self.scorer.tau_auto, "abstain_if_none": self.scorer.tau_none},
            "candidate_stats": stats,
            # every plate that was scored, not only the top_n shown: a later change
            # to any of them can change this answer
            "candidate_plates": plates,
        }


def _agree_text(seen, true, score, kind="colour"):
    if seen is None or str(seen).upper() in context.UNKNOWN or true is None:
        return {"seen": seen, "registered": true, "verdict": "no evidence"}
    if kind == "colour":
        verdict = "agrees" if score > 0 else "differs"
    else:
        verdict = "agrees" if score else "differs"
    return {"seen": seen, "registered": true, "verdict": verdict, "score": round(float(score), 3)}


def _model_text(seen_mm, true_mm, agree):
    seen = " ".join(x for x in seen_mm if x) or None
    true = " ".join(x for x in true_mm if x) or None
    if agree is None:
        return {"seen": seen, "registered": true, "verdict": "no evidence"}
    verdict = {1.0: "same model", 0.5: "sibling model", 0.15: "same make", 0.6: "same make",
               0.0: "different vehicle"}.get(agree, f"{agree}")
    return {"seen": seen, "registered": true, "verdict": verdict, "score": agree}


# ======================================================================
# Agency records whose plate matches no registered vehicle (cleansing A4)
# ======================================================================

RECORD_FEATURES = ["plate_ll", "lev_sim", "chassis_match", "chassis_known", "name_sim",
                   "name_known", "model_ev", "colour_ev"]
RECORD_NONE = ["const", "best_plate_ll", "chassis_unmatched", "self_gap"]


@dataclass
class AgencyRecord:
    plate: str
    owner: Optional[str] = None
    chassis: Optional[str] = None
    description: Optional[str] = None
    colour: Optional[str] = None


class RecordResolver:
    def __init__(self, registry: Dict[str, Dict], channel: NoisyChannel,
                 scorer: ConditionalLogit, index: Optional[PlateIndex] = None):
        self.registry = registry
        self.channel = channel
        self.scorer = scorer
        self.index = index if index is not None else PlateIndex(registry)
        self.by_chassis = {v.get("chassis"): p for p, v in registry.items() if v.get("chassis")}

    def refresh_keys(self):
        self.by_chassis = {v.get("chassis"): p for p, v in self.registry.items() if v.get("chassis")}

    def featurise(self, rec: AgencyRecord):
        plate = plate_text.normalise(rec.plate) or ""
        cands, stats = self.index.candidates([plate]) if plate else ({}, {})
        # A data-entry slip is one or two keystrokes. The TF-IDF channel exists for
        # heavily garbled OCR and brings in plates five edits away; for records it
        # only offers the scorer a same-model vehicle with a hopeless plate.
        cands = {p: set(c) for p, c in cands.items() if set(c) - {"tfidf"}}
        if rec.chassis and rec.chassis in self.by_chassis:
            cands.setdefault(self.by_chassis[rec.chassis], set()).add("chassis")
        rec_mm = context.parse_vehicle(rec.description) if rec.description else (None, None)
        plates, rows, evidence = [], [], {}
        for p in cands:
            v = self.registry.get(p)
            if not v:
                continue
            ll = -self.channel.cost(plate, p) if plate else -30.0
            lev = ed_similarity(plate, p) if plate else 0.0
            ck = float(bool(rec.chassis))
            cm = float(bool(rec.chassis) and rec.chassis == v.get("chassis"))
            ns, why = context.name_similarity(rec.owner, v.get("owner")) if rec.owner else (0.0, "no name")
            nk = float(bool(rec.owner))
            agree = context.model_agreement(rec_mm, context.parse_vehicle(v.get("model"), v.get("make")))
            mev = 0.0 if agree is None else agree - 0.4
            cf_rec, cf_v = context.colour_family(rec.colour), context.colour_family(v.get("colour"))
            cev = 0.0 if not (cf_rec and cf_v) else (0.5 if cf_rec == cf_v else -0.5)
            rows.append(np.array([ll, lev, cm, ck, ns, nk, mev, cev]))
            plates.append(p)
            evidence[p] = {"plate_ops": self.channel.explain(plate, p) if plate else [],
                           "chassis": ("matches" if cm else ("differs" if ck else "not on record")),
                           "name": why, "name_similarity": ns,
                           "model": _model_text(rec_mm, context.parse_vehicle(v.get("model"), v.get("make")), agree)}
        F = np.vstack(rows) if rows else np.zeros((0, len(RECORD_FEATURES)))
        best_ll = float(F[:, 0].max()) if len(F) else -30.0
        unmatched = float(bool(rec.chassis) and rec.chassis not in self.by_chassis)
        own = -self.channel.cost(plate, plate) if (plate and plate_text.is_valid(plate)) else None
        gap = 0.0 if own is None else float(np.clip(own - best_ll, 0.0, SELF_GAP_CAP))
        g = np.array([1.0, best_ll, unmatched, gap])
        return plates, F, g, evidence, cands

    def resolve(self, rec: AgencyRecord, top_n: int = 5) -> Dict:
        plates, F, g, evidence, cands = self.featurise(rec)
        p = self.scorer.probabilities(F, g)
        order = sorted(range(len(plates)), key=lambda i: -p[i])
        out = [{"plate": plates[i], "probability": round(float(p[i]), 4),
                "channels": sorted(cands.get(plates[i], ())), "evidence": evidence[plates[i]]}
               for i in order[:top_n]]
        i_top, p_top, p_none, band = self.scorer.decide_probs(p)
        return {"candidates": out, "none_probability": round(p_none, 4), "decision": band,
                "best": out[0]["plate"] if (out and band == BAND_AUTO) else None,
                "best_probability": round(p_top, 4)}
