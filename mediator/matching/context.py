"""
Contextual evidence: what the camera saw versus what the register says.

Each attribute is compared with the measure its representation calls for
(lecture slide 6): colour as a category with a learned confusion matrix,
make/model by catalog lookup with a fuzzy fallback, owner names with
Monge-Elkan over Jaro-Winkler plus Soundex, and sightings by travel physics.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from datetime import datetime
from typing import Dict, Iterable, Optional, Tuple

import catalog
from .measures import jaro_winkler, monge_elkan, soundex

UNKNOWN = {"", "UNKNOWN", "NONE", "NULL", "NA", "N/A", None}


# ======================================================================
# Colour
# ======================================================================

def colour_family(text) -> Optional[str]:
    if text is None or str(text).strip().upper() in UNKNOWN:
        return None
    return catalog.colour_family(text)


class ColourModel:
    """P(camera reports seen | true family), learned from labelled captures."""

    def __init__(self, alpha: float = 1.0):
        self.alpha = alpha
        self.p: Dict[str, Dict[str, float]] = {
            t: dict(row) for t, row in catalog.CAMERA_COLOUR_CONFUSION.items()}
        self.trained_on = 0

    def fit(self, pairs: Iterable[Tuple[str, str]]) -> "ColourModel":
        counts = defaultdict(Counter)
        n = 0
        for true, seen in pairs:
            t, s = colour_family(true), colour_family(seen)
            if t and s:
                counts[t][s] += 1
                n += 1
        fams = list(catalog.COLOURS)
        for t in fams:
            row = counts.get(t, Counter())
            total = sum(row.values())
            self.p[t] = {s: (row.get(s, 0) + self.alpha) / (total + self.alpha * len(fams))
                         for s in fams}
        self.trained_on = n
        return self

    def log_likelihood(self, seen, true) -> float:
        """log P(seen | true) minus log of the average P(seen); 0 when unknown."""
        s, t = colour_family(seen), colour_family(true)
        if not s or not t:
            return 0.0
        p = self.p.get(t, {}).get(s, 1e-3)
        base = sum(row.get(s, 1e-3) for row in self.p.values()) / max(len(self.p), 1)
        return math.log(p / base)

    def to_json(self):
        return {"alpha": self.alpha, "p": self.p, "trained_on": self.trained_on}

    @classmethod
    def from_json(cls, data):
        m = cls(data.get("alpha", 1.0))
        m.p, m.trained_on = data["p"], data.get("trained_on", 0)
        return m


# ======================================================================
# Make and model
# ======================================================================

_MODEL_NAMES = sorted(((m[1], m[0]) for m in catalog.MODELS), key=lambda x: -len(x[0]))
_WORD = re.compile(r"[A-Z0-9]+")


def _norm(text) -> str:
    return " ".join(_WORD.findall(str(text or "").upper()))


def parse_vehicle(text, make_hint=None) -> Tuple[Optional[str], Optional[str]]:
    """(canonical make, canonical model) from any agency's wording."""
    if text is None or str(text).strip().upper() in UNKNOWN:
        return (catalog.canonical_make(make_hint) if make_hint else None), None
    t = f" {_norm(text)} "
    make = catalog.canonical_make(make_hint) if make_hint else None
    for model, mk in _MODEL_NAMES:
        if f" {_norm(model)} " in t:
            return (make or mk), model
    # fuzzy fallback, token by token
    best, best_s = None, 0.0
    tokens = t.split()
    for model, mk in _MODEL_NAMES:
        mt = _norm(model).split()
        s = monge_elkan(" ".join(mt), " ".join(tokens), symmetric=False)
        if s > best_s:
            best, best_s = (mk, model), s
    if best and best_s >= 0.92:
        return (make or best[0]), best[1]
    return (make or catalog.canonical_make(text)), None


def model_agreement(a: Tuple[Optional[str], Optional[str]],
                    b: Tuple[Optional[str], Optional[str]]) -> Optional[float]:
    """1 same model, 0.5 sibling, 0.15 same make, 0 different; None if unknown."""
    (ma, mo_a), (mb, mo_b) = a, b
    if mo_a and mo_b:
        if mo_a == mo_b:
            return 1.0
        ea = catalog.model_entry(mo_a)
        if ea and mo_b in ea[4]:
            return 0.5
        eb = catalog.model_entry(mo_b)
        if eb and mo_a in eb[4]:
            return 0.5
        if ma and mb and ma == mb:
            return 0.15
        return 0.0
    if ma and mb:
        return 0.6 if ma == mb else 0.0
    return None


MODEL_CATEGORIES = ("same model", "sibling model", "same make", "different vehicle", "no evidence")
TYPE_CATEGORIES = ("agrees", "differs", "no evidence")


def agreement_category(seen_mm, true_mm) -> str:
    a = model_agreement(seen_mm, true_mm)
    if a is None:
        return "no evidence"
    if a == 1.0:
        return "same model"
    if a == 0.5:
        return "sibling model"
    if a > 0.0:
        return "same make"
    return "different vehicle"


def type_category(seen_type, true_type) -> str:
    t = type_agreement(seen_type, true_type)
    return "no evidence" if t is None else ("agrees" if t else "differs")


class VehicleModel:
    """
    How much what the camera saw (make, model, body type) says about identity,
    learned as likelihood ratios:

        llr(category) = log P(category | the read is this vehicle)
                      - log P(category | the read is another vehicle)

    The camera's classifier errs (a sibling model 12% of the time, another
    make 3%), so "different vehicle" is strong evidence but not proof, and
    "sibling model" is mild support. A linear 0/0.5/1 score cannot express
    that; a learned ratio can.
    """

    def __init__(self, alpha: float = 1.0):
        self.alpha = alpha
        self.model_llr = {c: 0.0 for c in MODEL_CATEGORIES}
        self.type_llr = {c: 0.0 for c in TYPE_CATEGORIES}
        self.trained_on = 0

    def _ratios(self, pos: Counter, neg: Counter, cats) -> Dict[str, float]:
        npos, nneg, k = sum(pos.values()), sum(neg.values()), len(cats)
        out = {}
        for c in cats:
            pp = (pos.get(c, 0) + self.alpha) / (npos + self.alpha * k)
            pn = (neg.get(c, 0) + self.alpha) / (nneg + self.alpha * k)
            out[c] = 0.0 if c == "no evidence" else math.log(pp / pn)
        return out

    def fit(self, positives, negatives) -> "VehicleModel":
        """positives / negatives: (model category, type category) pairs."""
        positives, negatives = list(positives), list(negatives)
        self.model_llr = self._ratios(Counter(m for m, _ in positives), Counter(m for m, _ in negatives),
                                      MODEL_CATEGORIES)
        self.type_llr = self._ratios(Counter(t for _, t in positives), Counter(t for _, t in negatives),
                                     TYPE_CATEGORIES)
        self.trained_on = len(positives)
        return self

    def model_evidence(self, seen_mm, true_mm) -> float:
        return self.model_llr.get(agreement_category(seen_mm, true_mm), 0.0)

    def type_evidence(self, seen_type, true_type) -> float:
        return self.type_llr.get(type_category(seen_type, true_type), 0.0)

    def to_json(self):
        return {"alpha": self.alpha, "model_llr": self.model_llr, "type_llr": self.type_llr,
                "trained_on": self.trained_on}

    @classmethod
    def from_json(cls, data):
        m = cls(data.get("alpha", 1.0))
        m.model_llr, m.type_llr = data["model_llr"], data["type_llr"]
        m.trained_on = data.get("trained_on", 0)
        return m


def body_type_of(model: Optional[str]) -> Optional[str]:
    e = catalog.model_entry(model) if model else None
    return e[2] if e else None


def type_agreement(seen_type, true_type) -> Optional[float]:
    if not seen_type or str(seen_type).upper() in UNKNOWN or not true_type:
        return None
    return 1.0 if str(seen_type).lower() == str(true_type).lower() else 0.0


# ======================================================================
# Owner names
# ======================================================================

def _name_tokens(name: str):
    return [t for t in re.findall(r"[A-Za-z]+", str(name or "")) if t]


def name_similarity(a, b) -> Tuple[float, str]:
    """Same person written two ways? Monge-Elkan(JW) + initials + Soundex."""
    ta, tb = _name_tokens(a), _name_tokens(b)
    if not ta or not tb:
        return 0.0, "missing name"
    ua, ub = [t.upper() for t in ta], [t.upper() for t in tb]

    def tok_sim(x, y):
        if len(x) == 1 or len(y) == 1:                    # an initial
            return 1.0 if x[0] == y[0] else 0.0
        return jaro_winkler(x, y)

    def one_way(xs, ys):
        return sum(max(tok_sim(x, y) for y in ys) for x in xs) / len(xs)

    me = (one_way(ua, ub) + one_way(ub, ua)) / 2
    surname_a = max(ua, key=len)
    surname_b = max(ub, key=len)
    same_sound = soundex(surname_a) == soundex(surname_b)
    score = me
    why = [f"Monge-Elkan(JW) {me:.2f}"]
    if same_sound:
        score = min(1.0, score + 0.08)
        why.append(f"surnames sound alike ({soundex(surname_a)})")
    if sorted(ua) == sorted(ub) and ua != ub:
        why.append("same tokens, reordered")
    return round(score, 4), "; ".join(why)


# ======================================================================
# Journeys
# ======================================================================

def _gantries():
    try:
        from data_generator import GANTRIES
        return GANTRIES
    except Exception:                                    # noqa: BLE001
        return {}


def _km(a, b) -> float:
    (la1, lo1), (la2, lo2) = a, b
    r = 6371.0
    p1, p2 = math.radians(la1), math.radians(la2)
    dp, dl = p2 - p1, math.radians(lo2 - lo1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def _when(t):
    if isinstance(t, datetime):
        return t
    return datetime.fromisoformat(str(t).replace("Z", "").split(".")[0])


def travel_feasible(g1, t1, g2, t2, max_kmh: float = 150.0, slack_min: float = 15.0):
    """(feasible, km, implied km/h) for one vehicle seen at two gantries."""
    coords = _gantries()
    if g1 not in coords or g2 not in coords:
        return True, None, None
    km = _km(coords[g1], coords[g2])
    hours = abs((_when(t2) - _when(t1)).total_seconds()) / 3600.0
    allowed = max_kmh * (hours + slack_min / 60.0)
    kmh = km / hours if hours > 0 else float("inf")
    return km <= allowed, round(km, 1), (round(kmh, 1) if kmh != float("inf") else None)
