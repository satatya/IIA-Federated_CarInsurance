"""
Train the matcher and measure every alternative.

    python -m matching.train               (from the mediator folder)
    python -m matching.train --limit 600   (quick check on a subset)

Writes under models/:

- the OCR and typing noisy channels
- the colour model and the make/model model
- the read and record scorers
- eval_report.json and EVALUATION.md

Every number the UI and the report quote comes from here.

Protocol (lecture p82-83), cross-validated so that every capture is tested
once by a model that never saw its vehicle:

- Captures are split by vehicle into five folds. In turn, each fold is the
  test set, the next one validation and the other three training.
- In every round, everything learned is learned again from that round's
  training vehicles only: the noisy channel, the colour and make/model
  models, every scorer. Temperature, regularisation and decision bands are
  set on validation.
- Reported figures pool the five test folds; differences between methods
  come with a 95% interval from a bootstrap over vehicles.
- The deployed model is then fitted the same way on four folds, with the
  fifth for validation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from typing import Callable, Dict, List, Optional

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELS = os.path.join(HERE, "models")
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import catalog                                                     # noqa: E402
from matching import context, measures, plate_text                 # noqa: E402
from matching.index import ppjoin                                  # noqa: E402
from matching.noisy_channel import NoisyChannel                    # noqa: E402
from matching.resolver import (NONE_FEATURES, READ_FEATURES, RECORD_FEATURES,  # noqa: E402
                               RECORD_NONE, AgencyRecord, Read, RecordResolver, Resolver)
from matching.scorer import (BAND_ABSTAIN, BAND_AUTO, BAND_REVIEW, COSTS,  # noqa: E402
                             ConditionalLogit, bayes_bands, decide, outcome_cost)


# ======================================================================
# Data
# ======================================================================

K_FOLDS = 5


def fold_of(key: str, k: int = K_FOLDS) -> int:
    """Entity-disjoint folds: every capture of a vehicle lands in the same fold."""
    return int(hashlib.sha256(key.encode()).hexdigest(), 16) % k


def split_of(plate: str) -> str:
    """A fixed 60/20/20 split by vehicle (the agency-record scorer's synthetic records)."""
    h = int(hashlib.sha256(plate.encode()).hexdigest(), 16) % 10
    return "train" if h < 6 else ("val" if h < 8 else "test")


def load_registry(db_dir: str = HERE) -> Dict[str, Dict]:
    """The RTO register as the matcher sees it (canonical plate -> particulars)."""
    con = sqlite3.connect(os.path.join(db_dir, "rto.db"))
    reg = {}
    for mark, owner, body, chassis, maker, model, colour in con.execute(
            "SELECT registration_mark, holder_name, body_type, frame_serial, maker, model_name, "
            "body_colour FROM vehicle_register"):
        p = plate_text.normalise(mark)
        if p:
            reg[p] = {"owner": owner, "body_type": body, "chassis": chassis, "make": maker,
                      "model": model, "colour": context.colour_family(colour)}
    con.close()
    return reg


def _load(name):
    with open(os.path.join(MODELS, name)) as fh:
        return json.load(fh)


def capture_read(item: Dict, multipass: bool = True) -> Read:
    """A labelled capture as the resolver would receive it."""
    texts = []
    if multipass and item.get("ocr_passes"):
        texts = [(p["text"], max(float(p.get("confidence") or 0), 0.05), p["pass"])
                 for p in item["ocr_passes"]["passes"] if p.get("text")]
    if not texts and item.get("ocr_text"):
        texts = [(item["ocr_text"], max(float(item.get("read_score") or 0.5), 0.05), "original")]
    return Read(texts=texts, seen_colour=item.get("seen_colour"), seen_make=item.get("seen_make"),
                seen_model=item.get("seen_model"), seen_type=item.get("seen_type"),
                read_score=item.get("read_score"))


def recorded(item: Dict) -> str:
    """The single-pass OCR text a camera would have stored, normalised."""
    return plate_text.normalise(item.get("ocr_text")) or ""


# ======================================================================
# Featurisation (once per capture, shared by every combination)
# ======================================================================

def featurise_all(resolver: Resolver, items: List[Dict], multipass: bool) -> List[Dict]:
    out = []
    for it in items:
        hyps, plates, F, g, ev, (cands, stats) = resolver.featurise(capture_read(it, multipass))
        truth = it["true_plate"] if it["registered"] else None
        out.append({"F": F, "g": g, "plates": plates, "truth": truth,
                    "target": plates.index(truth) if truth in plates else len(plates),
                    "found": truth is None or truth in plates,
                    "channels": sorted(cands.get(truth, ())) if truth else [],
                    "item": it})
    return out


def with_columns(examples: List[Dict], idx: List[int], gidx: Optional[List[int]] = None) -> List[Dict]:
    """The same examples restricted to some feature columns (for ablations)."""
    out = []
    for e in examples:
        F = e["F"][:, idx] if len(e["F"]) else np.zeros((0, len(idx)))
        g = e["g"][gidx] if gidx is not None else e["g"]
        out.append(dict(e, F=F, g=g))
    return out


# ======================================================================
# Decisions and metrics
# ======================================================================

def ece(probs, correct, bins: int = 10) -> Optional[float]:
    """Expected calibration error of the top-label probability."""
    if not len(probs):
        return None
    p, c = np.asarray(probs, float), np.asarray(correct, float)
    if p.min() < 0 or p.max() > 1:
        return None
    idx = np.minimum((p * bins).astype(int), bins - 1)
    err = 0.0
    for b in range(bins):
        m = idx == b
        if m.any():
            err += m.mean() * abs(p[m].mean() - c[m].mean())
    return round(float(err), 4)


def kind_of(item: Dict) -> str:
    return item.get("kind") or ("registered" if item.get("registered") else "unregistered")


def metrics(rows: List[Dict], probabilistic: bool = True) -> Dict:
    """rows: dicts with band, correct (top is the true vehicle), none, p_top, item."""
    n = max(len(rows), 1)
    reg = [r for r in rows if not r["none"]]
    unreg = [r for r in rows if r["none"]]
    mis = [r for r in reg if recorded(r["item"]) != r["item"]["true_plate"]]
    twins = [r for r in reg if r["item"].get("twin")]
    by_kind = defaultdict(list)
    for r in unreg:
        by_kind[kind_of(r["item"])].append(r)
    bands = Counter(r["band"] for r in rows)
    autos = [r for r in rows if r["band"] == BAND_AUTO]
    cost = sum(outcome_cost(r["band"], r["correct"], r["none"]) for r in rows)

    def share(sub, f):
        return round(sum(1 for r in sub if f(r)) / len(sub), 4) if sub else None

    return {
        "n": len(rows), "n_registered": len(reg), "n_unregistered": len(unreg),
        "n_misread": len(mis), "n_twin": len(twins),
        "n_by_kind": {k: len(v) for k, v in sorted(by_kind.items())},
        "top1_registered": share(reg, lambda r: r["correct"]),
        "top1_misread": share(mis, lambda r: r["correct"]),
        "top1_twin": share(twins, lambda r: r["correct"]),
        "unregistered_not_attributed": share(unreg, lambda r: r["band"] != BAND_AUTO),
        "unregistered_abstained": share(unreg, lambda r: r["band"] == BAND_ABSTAIN),
        "not_attributed_by_kind": {k: share(v, lambda r: r["band"] != BAND_AUTO) for k, v in sorted(by_kind.items())},
        "abstained_by_kind": {k: share(v, lambda r: r["band"] == BAND_ABSTAIN) for k, v in sorted(by_kind.items())},
        "auto_share": round(bands[BAND_AUTO] / n, 4),
        "review_share": round(bands[BAND_REVIEW] / n, 4),
        "abstain_share": round(bands[BAND_ABSTAIN] / n, 4),
        "auto_precision": share(autos, lambda r: r["correct"] and not r["none"]),
        "wrong_auto": sum(1 for r in autos if not (r["correct"] and not r["none"])),
        "missed": sum(1 for r in reg if r["band"] == BAND_ABSTAIN),
        "expected_cost_per_read": round(cost / n, 4),
        "ece": ece([r["p_top"] for r in rows], [r["correct"] and not r["none"] for r in rows])
        if probabilistic else None,
    }


def row_costs(rows: List[Dict]) -> np.ndarray:
    return np.array([outcome_cost(r["band"], r["correct"], r["none"]) for r in rows])


def cost_difference(rows_x: List[Dict], rows_f: List[Dict], draws: int = 2000, seed: int = 0) -> Dict:
    """
    Mean cost per read of x minus the final model's, on the same reads, with a
    95% interval from a bootstrap that resamples vehicles (a vehicle's reads
    are not independent of each other).
    """
    assert [r["item"]["id"] for r in rows_x] == [r["item"]["id"] for r in rows_f], "rows not aligned"
    diff = row_costs(rows_x) - row_costs(rows_f)
    groups = defaultdict(lambda: [0.0, 0])
    for d, r in zip(diff, rows_f):
        g = groups[r["item"]["true_plate"]]
        g[0] += d
        g[1] += 1
    sums = np.array([g[0] for g in groups.values()])
    counts = np.array([g[1] for g in groups.values()])
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(sums), size=(draws, len(sums)))
    means = sums[idx].sum(1) / counts[idx].sum(1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return {"mean": round(float(diff.mean()), 4), "lo": round(float(lo), 4), "hi": round(float(hi), 4),
            "vehicles": len(sums)}


# ---- conditional logit -------------------------------------------------

L2_GRID = (0.00001, 0.00003, 0.0001, 0.0003, 0.001, 0.003, 0.01, 0.03, 0.1)


def fit_logit(train_ex, val_ex, names, none_names, min_temperature: float = 0.05,
              l2_grid=L2_GRID) -> ConditionalLogit:
    """
    Maximum likelihood on train. On validation: the L2 strength and the
    temperature that give the best likelihood, then the decision bands.
    """
    tr = [(e["F"], e["g"], e["target"]) for e in train_ex if e["found"]]
    va = [(e["F"], e["g"], e["target"]) for e in val_ex if e["found"]]
    best, search = None, []
    for l2 in l2_grid:
        m = ConditionalLogit(names, none_names, l2=l2).fit(tr)
        m.fit_temperature(va, min_t=min_temperature)
        nll = m.nll(va)
        search.append({"l2": l2, "temperature": round(m.temperature, 3), "val_nll": round(nll, 5)})
        if best is None or nll < best[0]:
            best = (nll, m)
    model = best[1]
    outcomes = []
    for e in val_ex:
        i, p_top, p_none, _ = model.decide_probs(model.probabilities(e["F"], e["g"]))
        outcomes.append((p_top, p_none, i >= 0 and e["plates"][i] == e["truth"], e["truth"] is None))
    model.report["bands"] = model.choose_bands(outcomes)
    model.report["trained_on"] = len(tr)
    model.report["l2_search"] = search
    if model.temperature >= 45:
        print(f"    note: temperature {model.temperature:.2f} is at the edge of its range")
    return model


def logit_rows(model: ConditionalLogit, examples, tau=None) -> List[Dict]:
    ta, tn = tau or (model.tau_auto, model.tau_none)
    rows = []
    for e in examples:
        p = model.probabilities(e["F"], e["g"])
        i, p_top, p_none, _ = model.decide_probs(p)
        top = e["plates"][i] if i >= 0 else None
        rows.append({"p_top": p_top, "p_none": p_none, "band": decide(p_top, p_none, ta, tn),
                     "correct": top is not None and top == e["truth"] and _unique_max(p[:-1]),
                     "none": e["truth"] is None, "top": top, "item": e["item"]})
    return rows


def redecide(rows: List[Dict], tau_auto: float, tau_none: float) -> List[Dict]:
    return [dict(r, band=decide(r["p_top"], r["p_none"], tau_auto, tau_none)) for r in rows]


def _unique_max(values) -> bool:
    """A tie for first place is not a correct answer: candidate order is arbitrary."""
    v = np.asarray(values, float)
    return len(v) > 0 and int(np.sum(v >= v.max() - 1e-9)) == 1


# ---- single-score baselines (one number per candidate) -------------------

def band_single(s: float, hi: float, lo: float) -> str:
    """Fellegi-Sunter shape: link above hi, non-link below lo, clerical review between."""
    return BAND_AUTO if s >= hi else (BAND_ABSTAIN if s < lo else BAND_REVIEW)


def score_rows(examples, score: Callable[[Dict, int], float]) -> List[Dict]:
    rows = []
    for e in examples:
        if not e["plates"]:
            rows.append({"s": -1e9, "top": None, "correct": False, "none": e["truth"] is None,
                         "item": e["item"]})
            continue
        s = [score(e, j) for j in range(len(e["plates"]))]
        j = int(np.argmax(s))
        rows.append({"s": float(s[j]), "top": e["plates"][j],
                     "correct": e["plates"][j] == e["truth"] and _unique_max(s),
                     "none": e["truth"] is None, "item": e["item"]})
    return rows


def tune_single(rows: List[Dict]):
    """Two thresholds on one score, chosen on validation by expected cost."""
    s = np.array([r["s"] for r in rows])
    ok = np.array([r["correct"] and not r["none"] for r in rows])
    nn = np.array([r["none"] for r in rows])
    real = s[s > -1e8]
    grid = np.unique(np.quantile(real, np.linspace(0, 1, 101))) if len(real) else np.array([0.0])
    grid = np.concatenate([grid, [grid.max() + 1e-6]])
    best = None
    for hi in grid:
        auto = s >= hi
        base = float(np.sum(auto & ~ok)) * COSTS["wrong_auto"]
        for lo in grid[grid <= hi]:
            abst = ~auto & (s < lo)
            rev = ~auto & ~abst
            c = base + rev.sum() * COSTS["review"] + np.sum(abst & ~nn) * COSTS["missed"]
            if best is None or c < best[0]:
                best = (c, float(hi), float(lo))
    return best[1], best[2]


def apply_single(rows, hi, lo, probabilistic=False) -> List[Dict]:
    return [dict(r, band=band_single(r["s"], hi, lo), p_top=max(r["s"], 0.0) if probabilistic else 0.0,
                 p_none=0.0) for r in rows]


# ======================================================================
# The ways of combining the evidence
# ======================================================================

class Combo:
    """One way of turning the evidence into decisions, fitted on one round's training vehicles."""

    def __init__(self, name: str, multipass: bool, rows_fn: Callable[[List[Dict]], List[Dict]],
                 probabilistic: bool = True, model: Optional[ConditionalLogit] = None, info: Optional[Dict] = None):
        self.name, self.multipass, self.rows_fn = name, multipass, rows_fn
        self.probabilistic, self.model, self.info = probabilistic, model, info or {}

    def rows(self, examples: List[Dict]) -> List[Dict]:
        return self.rows_fn(examples)


COMBO_NAMES = {
    "a": "Best single measure + two thresholds",
    "b": "Learned noisy channel alone (softmax + threshold)",
    "c": "Fellegi-Sunter (binned m/u weights, two thresholds)",
    "d": "Conditional logit, string features only (no context)",
    "e": "Conditional logit, context, single OCR pass",
    "f": "Conditional logit, context + multi-pass OCR (final)",
    "g": "Gradient-boosted trees + isotonic calibration (pairwise)",
}
STRING_FEATURES = ("plate_ll", "lev_sim", "tfidf_cos", "jaccard2", "exact", "lookalike")


def fit_combos(resolver: Resolver, ex: Dict, ex1: Dict) -> Dict[str, Combo]:
    col = {n: i for i, n in enumerate(READ_FEATURES)}
    string_cols = [col[n] for n in STRING_FEATURES]
    # the string-only ablation must not see context through the none option either
    none_string = [i for i, n in enumerate(NONE_FEATURES) if n != "best_ctx"]
    combos = {}

    final = fit_logit(ex["train"], ex["val"], READ_FEATURES, NONE_FEATURES)
    combos["f"] = Combo(COMBO_NAMES["f"], True, lambda exs: logit_rows(final, exs), model=final)

    m_e = fit_logit(ex1["train"], ex1["val"], READ_FEATURES, NONE_FEATURES)
    combos["e"] = Combo(COMBO_NAMES["e"], False, lambda exs: logit_rows(m_e, exs), model=m_e)

    def strings(exs):
        return with_columns(exs, string_cols, none_string)
    m_d = fit_logit(strings(ex["train"]), strings(ex["val"]), [READ_FEATURES[i] for i in string_cols],
                    [NONE_FEATURES[i] for i in none_string])
    combos["d"] = Combo(COMBO_NAMES["d"], True, lambda exs: logit_rows(m_d, strings(exs)), model=m_d)

    def channel_only(exs):
        return with_columns(exs, [col["plate_ll"]], [0])
    m_b = fit_logit(channel_only(ex1["train"]), channel_only(ex1["val"]), ["plate_ll"], ["const"])
    combos["b"] = Combo(COMBO_NAMES["b"], False, lambda exs: logit_rows(m_b, channel_only(exs)), model=m_b)

    combos["a"] = best_single_measure(resolver, ex1)
    combos["c"] = fellegi_sunter(ex)
    g = gbdt(ex)
    if g:
        combos["g"] = g
    return combos


def best_single_measure(resolver, ex1) -> Combo:
    """Each lecture measure as a scorer over the same candidates; keep the best on validation."""
    fns = dict(measures.MEASURES)
    fns["TF-IDF cosine (2-grams)"] = resolver.index.cosine
    best = None
    for name, fn in fns.items():
        def score(e, j, fn=fn):
            return fn(recorded(e["item"]), e["plates"][j])
        val = score_rows(ex1["val"], score)
        hi, lo = tune_single(val)
        val_cost = metrics(apply_single(val, hi, lo), probabilistic=False)["expected_cost_per_read"]
        if best is None or val_cost < best[0]:
            best = (val_cost, name, score, hi, lo)
    _, name, score, hi, lo = best
    return Combo(f"{COMBO_NAMES['a']} ({name})", False,
                 lambda exs: apply_single(score_rows(exs, score), hi, lo, probabilistic=True),
                 info={"measure": name, "threshold_auto": round(hi, 4), "threshold_abstain": round(lo, 4)})


def fellegi_sunter(ex) -> Combo:
    """Naive Bayes over binned features: weight = sum of log(m/u) (lecture p5)."""
    names = READ_FEATURES
    pooled = np.vstack([e["F"] for e in ex["train"] if len(e["F"])])
    edges = [np.unique(np.quantile(pooled[:, i], [0.2, 0.4, 0.6, 0.8])) for i in range(len(names))]
    nb = [len(ed) + 1 for ed in edges]
    m = [np.ones(k) for k in nb]
    u = [np.ones(k) for k in nb]
    for e in ex["train"]:
        if not len(e["F"]):
            continue
        bins = np.stack([np.searchsorted(edges[i], e["F"][:, i]) for i in range(len(names))], 1)
        for r in range(len(e["F"])):
            tgt = m if r == e["target"] else u
            for i in range(len(names)):
                tgt[i][bins[r, i]] += 1
    w = [np.log((m[i] / m[i].sum()) / (u[i] / u[i].sum())) for i in range(len(names))]

    def score(e, j):
        return float(sum(w[i][int(np.searchsorted(edges[i], e["F"][j, i]))] for i in range(len(names))))
    hi, lo = tune_single(score_rows(ex["val"], score))
    return Combo(COMBO_NAMES["c"], True, lambda exs: apply_single(score_rows(exs, score), hi, lo),
                 probabilistic=False, info={"threshold_link": round(hi, 3), "threshold_nonlink": round(lo, 3)})


def gbdt(ex) -> Optional[Combo]:
    try:
        from sklearn.ensemble import HistGradientBoostingClassifier
        from sklearn.isotonic import IsotonicRegression
    except ImportError:
        return None

    def pairs(exs):
        X, y = [], []
        for e in exs:
            for r in range(len(e["F"])):
                X.append(e["F"][r])
                y.append(int(r == e["target"]))
        return np.array(X), np.array(y)
    X, y = pairs(ex["train"])
    clf = HistGradientBoostingClassifier(max_iter=200, learning_rate=0.08, random_state=0).fit(X, y)
    Xv, yv = pairs(ex["val"])
    iso = IsotonicRegression(out_of_bounds="clip").fit(clf.predict_proba(Xv)[:, 1], yv)
    cache = {}

    def score(e, j):
        key = id(e)
        if key not in cache:
            cache[key] = iso.predict(clf.predict_proba(e["F"])[:, 1])
        return float(cache[key][j])
    hi, lo = tune_single(score_rows(ex["val"], score))
    return Combo(COMBO_NAMES["g"], True, lambda exs: apply_single(score_rows(exs, score), hi, lo, probabilistic=True),
                 info={"threshold_auto": round(hi, 4), "threshold_abstain": round(lo, 4)})


# ======================================================================
# What is learned from training vehicles
# ======================================================================

def fit_read_components(train_items: List[Dict], registry: Dict, gt: Dict, rng: random.Random):
    """The OCR noisy channel, the colour model and the make/model model, from training vehicles only."""
    true_colour = {p: v["colour"] for p, v in gt["vehicles"].items()}
    plates = [it for it in train_items if kind_of(it) != "junk"]
    # NoisyChannel.fit takes (truth, observed) pairs
    channel = NoisyChannel("ocr").fit([(it["true_plate"], plate_text.normalise(p["text"]) or "")
                                       for it in plates for p in it["ocr_passes"]["passes"]])
    colour_model = context.ColourModel().fit(
        [(true_colour.get(it["true_plate"]), it["seen_colour"]) for it in plates
         if it["true_plate"] in true_colour])
    # what the camera's make/model/type classification is worth: the same vehicle
    # (positives) against another registered vehicle (negatives)
    plates_all = sorted(registry)
    pos, neg = [], []
    for it in plates:
        if not it["registered"]:
            continue
        seen_mm = context.parse_vehicle(it.get("seen_model"), make_hint=it.get("seen_make"))
        for plate, bucket in [(it["true_plate"], pos)] + [(rng.choice(plates_all), neg) for _ in range(3)]:
            if bucket is neg and plate == it["true_plate"]:
                continue
            v = registry[plate]
            true_mm = context.parse_vehicle(v["model"], make_hint=v["make"])
            bucket.append((context.agreement_category(seen_mm, true_mm),
                           context.type_category(it.get("seen_type"), v.get("body_type"))))
    vehicle_model = context.VehicleModel().fit(pos, neg)
    return channel, colour_model, vehicle_model


def fit_typing(typed: List[Dict]) -> NoisyChannel:
    return NoisyChannel("typing").fit([(q["true_plate"], q["typed"]) for q in typed])


# ======================================================================
# Stress tests: hand-made reads every combination is scored on
# ======================================================================

def _stress_item(read: Read, truth: str, source: Dict, kind: str) -> Dict:
    return {"id": f"{kind}:{source['id']}", "true_plate": truth, "registered": True, "kind": "registered",
            "twin": source.get("twin"), "quality": kind, "ocr_text": read.texts[0][0]}


def occlusion_cases(items, gt, registry):
    """
    Near-twin plates differ in one character. Hide exactly that character and
    the read is equally close to both plates, so only the camera's colour, make
    and model can say which vehicle passed. Each case uses a real capture of
    the true vehicle for its context.
    """
    partner = {}
    for a, b in gt["twins"]:
        if a in registry and b in registry:
            partner[a], partner[b] = b, a
    cases = []
    for it in items:
        truth = it["true_plate"]
        other = partner.get(truth)
        if not other or len(other) != len(truth):
            continue
        diff = [i for i in range(len(truth)) if truth[i] != other[i]]
        if len(diff) != 1:
            continue
        hidden = truth[:diff[0]] + truth[diff[0] + 1:]
        read = Read(texts=[(hidden, 0.8, "occluded")], seen_colour=it.get("seen_colour"),
                    seen_make=it.get("seen_make"), seen_model=it.get("seen_model"),
                    seen_type=it.get("seen_type"), read_score=0.8)
        cases.append((read, truth, _stress_item(read, truth, it, "occluded")))
    return cases


LOOKALIKE = {"0": "OD", "O": "0D", "D": "0O", "1": "IL", "I": "1L", "L": "1I", "8": "B", "B": "8",
             "5": "S", "S": "5", "2": "Z", "Z": "2", "6": "G", "G": "6", "4": "A", "A": "4", "7": "T",
             "T": "7"}


def heavy_noise_cases(items, rng):
    """Two extra OCR-style errors (lookalike swap or dropped character) on each registered read."""
    cases = []
    for it in items:
        if not it["registered"]:
            continue
        text = recorded(it) or it["true_plate"]
        for _ in range(2):
            i = rng.randrange(len(text))
            if text[i] in LOOKALIKE and rng.random() < 0.7:
                text = text[:i] + rng.choice(LOOKALIKE[text[i]]) + text[i + 1:]
            else:
                text = text[:i] + text[i + 1:]
        read = Read(texts=[(text, 0.5, "noisy")], seen_colour=it.get("seen_colour"),
                    seen_make=it.get("seen_make"), seen_model=it.get("seen_model"),
                    seen_type=it.get("seen_type"), read_score=0.5)
        cases.append((read, it["true_plate"], _stress_item(read, it["true_plate"], it, "noisy")))
    return cases


def featurise_cases(resolver: Resolver, cases) -> List[Dict]:
    out = []
    for read, truth, item in cases:
        hyps, plates, F, g, ev, (cands, stats) = resolver.featurise(read)
        out.append({"F": F, "g": g, "plates": plates, "truth": truth,
                    "target": plates.index(truth) if truth in plates else len(plates),
                    "found": truth in plates, "channels": sorted(cands.get(truth, ())), "item": item})
    return out


STRESS = {
    "occluded_twin": "the character that separates two registered near-twin plates is unreadable",
    "heavy_noise": "two extra OCR-style errors added to every registered read",
}


# ======================================================================
# Measures alone, and typed plates, ranking the whole register
# ======================================================================

def measure_bakeoff(registry, channel, index, items, rng, n_correct: int = 40) -> Dict:
    """
    Rank every registered plate against a capture's recorded OCR text, one
    measure at a time. Misread captures are where measures differ; a sample of
    correctly read ones checks that each measure puts an exact reading first.
    Returns counts, so rounds can be pooled.
    """
    plates = sorted(registry)
    fns = dict(measures.MEASURES)
    fns["TF-IDF cosine (2-grams)"] = index.cosine
    fns["Learned noisy channel"] = lambda q, p: -channel.cost(q, p)
    reg = [it for it in items if it["registered"] and recorded(it)]
    misread = [it for it in reg if recorded(it) != it["true_plate"]]
    correct = [it for it in reg if recorded(it) == it["true_plate"]]
    sample = rng.sample(correct, min(n_correct, len(correct)))
    out = {}
    for name, fn in fns.items():
        acc = {k: [0, 0, 0.0, 0] for k in ("misread", "twin_misread", "correct_sample")}
        for it in misread + sample:
            q, truth = recorded(it), it["true_plate"]
            ts = fn(q, truth)
            rank = 1 + sum(1 for p in plates if p != truth and fn(q, p) >= ts)   # ties count against
            keys = ["correct_sample"] if q == truth else (["misread"] + (["twin_misread"] if it["twin"] else []))
            for key in keys:
                a = acc[key]
                a[0] += rank == 1
                a[1] += rank <= 5
                a[2] += 1.0 / rank
                a[3] += 1
        out[name] = acc
    return out


def finish_bakeoff(pooled: Dict) -> Dict:
    out = {}
    for name, acc in pooled.items():
        out[name] = {k: {"top1": round(a / n, 4), "top5": round(b / n, 4), "mrr": round(c / n, 4), "n": n}
                     for k, (a, b, c, n) in acc.items() if n}
    return out


def typed_channel_eval(registry, ocr, typing, queries, limit: int = 40) -> Dict:
    """Typed plates (keyboard noise): which channel ranks the whole registry best. Counts."""
    from matching.noisy_channel import MixtureChannel
    plates = sorted(registry)
    channels = {"OCR channel": ocr, "Typing channel": typing,
                "Mixture (used for typed search)": MixtureChannel([ocr, typing])}
    qs = [q for q in queries if q["true_plate"] in registry][:limit]
    out = {}
    for name, ch in channels.items():
        top1 = top5 = 0
        for q in qs:
            ts = -ch.cost(q["typed"], q["true_plate"])
            rank = 1 + sum(1 for p in plates if p != q["true_plate"] and -ch.cost(q["typed"], p) >= ts)
            top1 += rank == 1
            top5 += rank <= 5
        out[name] = [top1, top5, len(qs)]
    return out


# ======================================================================
# One round of cross-validation
# ======================================================================

def run_fold(k: int, folds: List[List[Dict]], registry: Dict, gt: Dict, typed: List[Dict],
             bakeoff: bool = True) -> Dict:
    t0 = time.time()
    K = len(folds)
    rng = random.Random(1000 + k)
    test, val = folds[k], folds[(k + 1) % K]
    train = [it for j, f in enumerate(folds) if j not in (k, (k + 1) % K) for it in f]
    channel, colour_model, vehicle_model = fit_read_components(train, registry, gt, rng)
    resolver = Resolver(registry, channel, colour_model, ConditionalLogit(READ_FEATURES, NONE_FEATURES),
                        vehicle_model=vehicle_model)
    ex = {"train": featurise_all(resolver, train, True), "val": featurise_all(resolver, val, True),
          "test": featurise_all(resolver, test, True)}
    ex1 = {"train": featurise_all(resolver, train, False), "val": featurise_all(resolver, val, False),
           "test": featurise_all(resolver, test, False)}
    combos = fit_combos(resolver, ex, ex1)
    rows = {key: c.rows(ex["test"] if c.multipass else ex1["test"]) for key, c in combos.items()}
    stress = {}
    for name, cases in (("occluded_twin", occlusion_cases(test, gt, registry)),
                        ("heavy_noise", heavy_noise_cases(test, rng))):
        exs = featurise_cases(resolver, cases)
        stress[name] = {key: c.rows(exs) for key, c in combos.items()}
    test_folds = {k}
    train_folds = set(range(K)) - {k, (k + 1) % K}
    typing = fit_typing([q for q in typed if fold_of(q["true_plate"], K) in train_folds])
    typed_counts = typed_channel_eval(registry, channel, typing,
                                      [q for q in typed if fold_of(q["true_plate"], K) in test_folds])
    bake = measure_bakeoff(registry, channel, resolver.index, test, rng) if bakeoff else {}
    f = combos["f"].model
    summary = {"fold": k, "train": len(train), "val": len(val), "test": len(test),
               "seconds": round(time.time() - t0, 1),
               "final_l2": f.l2, "final_temperature": round(f.temperature, 3),
               "final_bands": {"tau_auto": f.tau_auto, "tau_none": f.tau_none},
               "names": {key: c.name for key, c in combos.items()},
               "probabilistic": {key: c.probabilistic for key, c in combos.items()},
               "info": {key: c.info for key, c in combos.items()},
               "cost": {key: metrics(r, combos[key].probabilistic)["expected_cost_per_read"]
                        for key, r in rows.items()}}
    print(f"  round {k + 1}/{K}: test {len(test)} captures, final model cost/read {summary['cost']['f']} "
          f"(l2 {f.l2}, T {f.temperature:.2f}) in {summary['seconds']}s", flush=True)
    return {"rows": rows, "stress": stress, "typed": typed_counts, "bake": bake, "summary": summary,
            "cand_multi": [_cand_view(e) for e in ex["test"]], "cand_single": [_cand_view(e) for e in ex1["test"]]}


def _cand_view(e: Dict) -> Dict:
    """What the candidate-generation report needs, without the feature matrices."""
    return {"truth": e["truth"], "plates": e["plates"], "channels": e["channels"],
            "item": {"quality": e["item"].get("quality")}}


def _run_fold_args(args):
    return run_fold(*args)


# ======================================================================
# Main
# ======================================================================

def main(argv=None):
    ap = argparse.ArgumentParser(description="Train and evaluate the plate matcher")
    ap.add_argument("--limit", type=int, default=0, help="use only the first N captures (quick check)")
    ap.add_argument("--folds", type=int, default=K_FOLDS, help="cross-validation rounds (default 5)")
    ap.add_argument("--jobs", type=int, default=1, help="rounds run in parallel processes")
    ap.add_argument("--skip-bakeoff", action="store_true", help="skip ranking the whole registry per measure")
    args = ap.parse_args(argv or [])
    if args.folds < 3:
        ap.error("--folds must be at least 3: each round needs a test fold, a validation fold "
                 "and at least one fold to train on")
    t_start = time.time()

    registry = load_registry()
    dataset = _load("match_dataset.json")
    typed = _load("typed_queries.json")
    with open(os.path.join(HERE, "ground_truth.json")) as fh:
        gt = json.load(fh)
    if args.limit:
        dataset = dataset[: args.limit]
    twin_plates = {p for pair in gt["twins"] for p in pair}
    for it in dataset:
        # "registered" means: the vehicle is in the register the matcher searches
        it["registered"] = it["true_plate"] in registry
        it["twin"] = it["true_plate"] in twin_plates
        # a vehicle the agencies know but the register does not hold is unregistered to the matcher
        if it.get("kind") in (None, "registered"):
            it["kind"] = "registered" if it["registered"] else "unregistered"
    K = args.folds
    folds = [[it for it in dataset if fold_of(it["true_plate"], K) == k] for k in range(K)]
    kinds = Counter(kind_of(it) for it in dataset)
    print(f"  registry {len(registry)} vehicles; {len(dataset)} captures in {K} folds of "
          f"{'/'.join(str(len(f)) for f in folds)} (split by vehicle); " +
          ", ".join(f"{k} {v}" for k, v in sorted(kinds.items())), flush=True)

    # ---- cross-validation ---------------------------------------------------
    jobs = [(k, folds, registry, gt, typed, not args.skip_bakeoff) for k in range(K)]
    if args.jobs > 1:
        from multiprocessing import get_context
        with get_context("spawn").Pool(min(args.jobs, K)) as pool:
            results = pool.map(_run_fold_args, jobs)
    else:
        results = [run_fold(*j) for j in jobs]

    names = results[0]["summary"]["names"]
    prob = results[0]["summary"]["probabilistic"]
    pooled = {key: [r for res in results for r in res["rows"][key]] for key in names}
    combos = {}
    for key in sorted(names):
        m = metrics(pooled[key], prob[key])
        by_fold = [res["summary"]["cost"][key] for res in results]
        name = names[key] if key != "a" else COMBO_NAMES["a"] + " (" + ", ".join(
            sorted({res["summary"]["info"]["a"]["measure"] for res in results})) + ")"
        wrong = [{"capture": r["item"]["id"], "kind": kind_of(r["item"]), "true_plate": r["item"]["true_plate"],
                  "recorded": recorded(r["item"]), "attributed_to": r["top"], "p": round(float(r["p_top"]), 4),
                  "passes": [p["text"] for p in (r["item"].get("ocr_passes") or {}).get("passes", [])],
                  "seen": [r["item"].get(k) for k in ("seen_colour", "seen_make", "seen_model")]}
                 for r in pooled[key] if r["band"] == BAND_AUTO and not (r["correct"] and not r["none"])]
        combos[key] = {"name": name, **m, "cost_by_fold": by_fold,
                       "cost_sd": round(float(np.std(by_fold)), 4),
                       "versus_final": None if key == "f" else cost_difference(pooled[key], pooled["f"]),
                       "wrong_autos": wrong[:20]}
    for key, m in combos.items():
        vs = m["versus_final"]
        print(f"    ({key}) {m['name'][:56]:<56} top-1 {m['top1_registered']:.1%}  misread "
              f"{m['top1_misread'] or 0:.1%}  wrong autos {m['wrong_auto']:>2}  cost/read "
              f"{m['expected_cost_per_read']:.4f}" + (f"  vs final {vs['mean']:+.4f} [{vs['lo']:+.4f}, {vs['hi']:+.4f}]"
                                                      if vs else ""))

    stress = {}
    for name, what in STRESS.items():
        rows_by = {key: [r for res in results for r in res["stress"][name][key]] for key in names}
        stress[name] = {"what": what, "cases": len(rows_by["f"]),
                        "models": {key: {"top1": metrics(rows, prob[key])["top1_registered"],
                                         "wrong_auto": metrics(rows, prob[key])["wrong_auto"],
                                         "review_share": metrics(rows, prob[key])["review_share"],
                                         "n": len(rows)} for key, rows in sorted(rows_by.items())}}
        print(f"  stress {name}: " + "; ".join(f"{k} top-1 {v['top1']:.1%} wrong {v['wrong_auto']}"
                                               for k, v in stress[name]["models"].items()))

    typed_eval = {}
    for name in results[0]["typed"]:
        a = np.sum([res["typed"][name] for res in results], axis=0)
        typed_eval[name] = {"n": int(a[2]), "top1": round(a[0] / max(a[2], 1), 4), "top5": round(a[1] / max(a[2], 1), 4)}
    print("  typed queries: " + "; ".join(f"{k} top-1 {v['top1']:.1%}" for k, v in typed_eval.items()))

    bake = {}
    if not args.skip_bakeoff:
        raw = defaultdict(lambda: defaultdict(lambda: [0, 0, 0.0, 0]))
        for res in results:
            for name, acc in res["bake"].items():
                for k2, a in acc.items():
                    t = raw[name][k2]
                    for i in range(4):
                        t[i] += a[i]
        bake = finish_bakeoff({n: dict(v) for n, v in raw.items()})
        for name, v in sorted(bake.items(), key=lambda kv: -kv[1].get("misread", {}).get("top1", 0)):
            print(f"    bake-off {name:<26} misread top-1 {v.get('misread', {}).get('top1', 0):.1%}  "
                  f"correctly read top-1 {v.get('correct_sample', {}).get('top1', 0):.1%}")

    cand = {"multi_pass": candidate_report([e for res in results for e in res["cand_multi"]], len(registry)),
            "single_pass": candidate_report([e for res in results for e in res["cand_single"]], len(registry))}
    print(f"  candidates: pair completeness {cand['multi_pass']['pair_completeness']:.2%} with "
          f"{cand['multi_pass']['avg_candidates']} per read (reduction {cand['multi_pass']['reduction_ratio']:.1%})")

    # ---- the final model under other band policies (pooled test reads) ------
    policies = {"tuned on validation (deployed)": None,
                "Bayes thresholds from the costs": bayes_bands(),
                "lecture p81 example (0.98 / 0.70)": (0.98, 0.70)}
    policy_report = {}
    for name, tau in policies.items():
        rows = pooled["f"] if tau is None else redecide(pooled["f"], *tau)
        m = metrics(rows)
        if tau is None:
            bands = [res["summary"]["final_bands"] for res in results]
            m.update(tau_auto=round(float(np.mean([b["tau_auto"] for b in bands])), 4),
                     tau_none=round(float(np.mean([b["tau_none"] for b in bands])), 4))
        else:
            m.update(tau_auto=round(tau[0], 4), tau_none=round(tau[1], 4))
        policy_report[name] = m

    # ---- the deployed model: four folds to fit, the fifth to validate ---------
    rng = random.Random(5)
    val = folds[0]
    train = [it for f in folds[1:] for it in f]
    channel, colour_model, vehicle_model = fit_read_components(train, registry, gt, rng)
    typing = fit_typing([q for q in typed if fold_of(q["true_plate"], K) != 0])
    resolver = Resolver(registry, channel, colour_model, ConditionalLogit(READ_FEATURES, NONE_FEATURES),
                        vehicle_model=vehicle_model)
    final = fit_logit(featurise_all(resolver, train, True), featurise_all(resolver, val, True),
                      READ_FEATURES, NONE_FEATURES)
    print(f"  deployed model: fitted on {len(train)} captures, validated on {len(val)}; l2 {final.l2}, "
          f"temperature {final.temperature:.2f}, bands {final.tau_auto:.3f} / {final.tau_none:.3f}; "
          f"make/model ratios: " + ", ".join(f"{k} {v:+.2f}" for k, v in vehicle_model.model_llr.items()))

    # ---- agency-record scorer ---------------------------------------------
    record_model, record_report = train_record_scorer(registry, typing, gt, rng)

    # ---- PPJoin ------------------------------------------------------------
    pp = ppjoin_report(registry, dataset)

    # ---- save --------------------------------------------------------------
    os.makedirs(MODELS, exist_ok=True)
    channel.save(os.path.join(MODELS, "noise_ocr.json"))
    typing.save(os.path.join(MODELS, "noise_typing.json"))
    with open(os.path.join(MODELS, "colour_model.json"), "w") as fh:
        json.dump(colour_model.to_json(), fh)
    with open(os.path.join(MODELS, "vehicle_model.json"), "w") as fh:
        json.dump(vehicle_model.to_json(), fh)
    final.report["weights"] = final.weights_table()
    final.save(os.path.join(MODELS, "scorer_read.json"))
    record_model.save(os.path.join(MODELS, "scorer_record.json"))

    report = {
        "built": time.strftime("%Y-%m-%d %H:%M"),
        "limit": args.limit or None,
        "protocol": {"folds": K, "split": "by vehicle", "rounds": [res["summary"] for res in results],
                     "deployed": {"train": len(train), "validation": len(val)}},
        "costs": COSTS,
        "data": {"registry": len(registry), "captures": len(dataset),
                 "folds": [len(f) for f in folds],
                 "by_kind": dict(sorted(kinds.items())),
                 "registered": sum(1 for it in dataset if it["registered"]),
                 "unregistered": sum(1 for it in dataset if not it["registered"]),
                 "misread_share": round(sum(1 for d in dataset if recorded(d) != d["true_plate"]
                                            and d["registered"]) / max(sum(1 for d in dataset if d["registered"]), 1), 4),
                 "by_quality": quality_table([d for d in dataset if d["registered"]])},
        "vehicle_model": vehicle_model.to_json(),
        "noisy_channel": {"trained_on": channel.trained_on, "top_confusions": channel.top_confusions(12),
                          "typing_trained_on": typing.trained_on, "typing_top": typing.top_confusions(8)},
        "measure_bakeoff": bake,
        "candidate_generation": cand,
        "stress": stress,
        "typed_queries": typed_eval,
        "combinations": combos,
        "final_model": {"weights": final.weights_table(), "temperature": final.temperature, "l2": final.l2,
                        "l2_search": final.report.get("l2_search"),
                        "bands": final.report.get("bands"), "policies": policy_report},
        "record_repair": record_report,
        "ppjoin": pp,
        "seconds": round(time.time() - t_start, 1),
    }
    with open(os.path.join(MODELS, "eval_report.json"), "w") as fh:
        json.dump(report, fh, indent=1, default=str)
    write_markdown(report)
    f = combos["f"]
    print(f"  wrote models/ in {report['seconds']}s. Final model over all {f['n']} test reads: top-1 "
          f"{f['top1_registered']:.1%}, auto precision {f['auto_precision']}, cost/read {f['expected_cost_per_read']}")
    return report


# ======================================================================
# Report pieces
# ======================================================================

def quality_table(dataset):
    t = defaultdict(lambda: [0, 0])
    for d in dataset:
        t[d["quality"]][0] += 1
        t[d["quality"]][1] += recorded(d) == d["true_plate"]
    return {q: {"captures": n, "ocr_exact": round(ok / n, 4)} for q, (n, ok) in t.items()}


def candidate_report(examples, registry_size):
    reg = [e for e in examples if e["truth"]]
    if not reg:
        return {}
    sizes = [len(e["plates"]) for e in examples]
    by_channel = Counter(ch for e in reg for ch in e["channels"])
    by_q = defaultdict(lambda: [0, 0])
    for e in reg:
        by_q[e["item"]["quality"]][0] += 1
        by_q[e["item"]["quality"]][1] += e["truth"] in e["plates"]
    found = sum(1 for e in reg if e["truth"] in e["plates"])
    return {"reads": len(reg),
            "pair_completeness": round(found / len(reg), 4),
            "missed": len(reg) - found,
            "avg_candidates": round(float(np.mean(sizes)), 1),
            "max_candidates": int(max(sizes)),
            "reduction_ratio": round(1 - float(np.mean(sizes)) / registry_size, 4),
            "true_vehicle_found_by_channel": {k: round(v / len(reg), 4) for k, v in sorted(by_channel.items())},
            "pair_completeness_by_quality": {q: round(h / c, 4) for q, (c, h) in sorted(by_q.items())}}


# ---------------------------------------------------------------------
# Agency-record scorer (cleansing: records whose plate matches nothing)
# ---------------------------------------------------------------------

def _synth_records(registry, rng, n, none_share=0.2, police_share=0.3):
    """
    Agency records with the generator's own error processes, plus orphans.
    About a third look like police records: no owner and no chassis, only a
    description such as "Swift (maruti)" and a colour, so the scorer learns
    how far a plate, a model and a colour alone can be trusted.
    """
    import data_generator as dg
    plates = sorted(registry)
    used = set(plates)
    out = []
    for _ in range(n):
        police = rng.random() < police_share
        if rng.random() < none_share:
            mark = None
            if rng.random() < 0.5:
                # a near miss: an unregistered vehicle whose plate is a keystroke or
                # two from a registered one; only the particulars can tell them apart
                for _ in range(20):
                    cand, _k = dg._typo_plate(rng, rng.choice(plates), used)
                    if cand and plate_text.is_valid(cand) and cand not in used:
                        mark = cand
                        used.add(cand)
                        break
            mark = mark or dg._mint_plate(rng, used)
            make, model = rng.choice(catalog.MODELS)[:2]
            if rng.random() < 0.5:
                # a hard negative: an unregistered vehicle of the same model as a
                # registered one, so model agreement alone cannot carry a match
                twin = registry[rng.choice(plates)]
                mk, mo = context.parse_vehicle(twin["model"], twin["make"])
                make, model = (mk or make), (mo or model)
            if police:
                out.append((AgencyRecord(plate=mark, description=f"{model} ({make.split()[0].lower()})",
                                         colour=rng.choice(list(catalog.COLOURS)).lower()), None))
                continue
            mark = dg._mint_plate(rng, used)
            make, model = rng.choice(catalog.MODELS)[:2]
            chassis = ("MA" + "".join(rng.choices("ABCDEFGHJKLMNPRSTUVWXYZ0123456789", k=15))
                       if rng.random() < 0.85 else None)
            owner = (f"{rng.choice(['Ravi', 'Asha', 'Imran', 'Neha', 'Karan', 'Divya'])} "
                     f"{rng.choice(['Mehta', 'Rao', 'Khan', 'Das', 'Iyer'])}")
            out.append((AgencyRecord(plate=mark, owner=owner, chassis=chassis,
                                     description=f"{make} {model}"), None))
            continue
        truth = rng.choice(plates)
        v = registry[truth]
        typo, _ = dg._typo_plate(rng, truth, used)
        if police:
            make, model = context.parse_vehicle(v["model"], v["make"])
            out.append((AgencyRecord(plate=typo or truth,
                                     description=f"{model} ({(make or '').split()[0].lower()})" if model and make
                                     and rng.random() < 0.9 else None,
                                     colour=(v.get("colour") or "").lower() if rng.random() < 0.9 else None), truth))
            continue
        name = v["owner"]
        if rng.random() < 0.15:
            name, _ = dg._name_variant(rng, name)
        make, model = context.parse_vehicle(v["model"], v["make"])
        out.append((AgencyRecord(plate=typo or truth, owner=name,
                                 chassis=v["chassis"] if rng.random() < 0.85 else None,
                                 description=" ".join(x for x in (make, model) if x)), truth))
    return out


def train_record_scorer(registry, typing, gt, rng):
    rr = RecordResolver(registry, typing, ConditionalLogit(RECORD_FEATURES, RECORD_NONE))
    pool = {p: v for p, v in registry.items() if split_of(p) != "test"}
    test = {p: v for p, v in registry.items() if split_of(p) == "test"}

    def featurise(pairs):
        out = []
        for rec, truth in pairs:
            plates, F, g, ev, c = rr.featurise(rec)
            out.append({"F": F, "g": g, "plates": plates, "truth": truth,
                        "target": plates.index(truth) if truth in plates else len(plates),
                        "found": truth is None or truth in plates})
        return out
    tr = featurise(_synth_records(pool, rng, 1600))
    te = featurise(_synth_records(test, rng, 500))
    cut = int(len(tr) * 0.75)
    # Synthetic records are separable, so on them the temperature would keep
    # falling towards zero and the scorer would grow arbitrarily sure of itself.
    # Real agency records are messier; the floor keeps borderline ones in review.
    # The regularisation stays fixed here: searching it would let the weights grow and the
    # temperature floor stop meaning anything.
    model = fit_logit(tr[:cut], tr[cut:], RECORD_FEATURES, RECORD_NONE, min_temperature=0.25, l2_grid=(0.05,))
    rr.scorer = model

    synth = Counter()
    for e in te:
        i, p_top, p_none, band = model.decide_probs(model.probabilities(e["F"], e["g"]))
        top = e["plates"][i] if i >= 0 else None
        good = (top == e["truth"]) if band == BAND_AUTO else (e["truth"] is None if band == BAND_ABSTAIN else True)
        synth[f"{band}:{'ok' if good else 'wrong'}"] += 1
        synth["top1_correct"] += top == e["truth"] and e["truth"] is not None
        synth["registered"] += e["truth"] is not None

    # the errors injected into the built databases
    real = defaultdict(Counter)
    con = sqlite3.connect(os.path.join(HERE, "insurance.db"))
    pol = {r[0]: r for r in con.execute(
        "SELECT policy_ref, insured_vehicle_no, insured_name, chassis_no, vehicle_desc FROM motor_policy")}
    con.close()
    con = sqlite3.connect(os.path.join(HERE, "police.db"))
    police = {r[0]: r for r in con.execute(
        "SELECT plate_marking, vehicle_desc, vehicle_colour FROM theft_and_scrap_register")}
    con.close()

    def tally(kind, res, truth):
        real[kind]["records"] += 1
        top = res["candidates"][0]["plate"] if res["candidates"] else None
        if res["decision"] == BAND_AUTO:
            real[kind]["auto_correct" if res["best"] == truth else "auto_wrong"] += 1
        elif res["decision"] == BAND_REVIEW:
            real[kind]["review_truth_first" if (truth and top == truth) else "review"] += 1
        else:
            real[kind]["left_alone" if truth is None else "abstained"] += 1

    typo_refs = set()
    for ref, anomalies in gt["insurance"].items():
        for a in anomalies:
            if a["anomaly"] == "typo" and ref in pol:
                typo_refs.add(ref)
                r = pol[ref]
                res = rr.resolve(AgencyRecord(plate=r[1], owner=r[2], chassis=r[3], description=r[4]))
                if a["true_plate"] in registry:
                    tally("insurance plate typos", res, a["true_plate"])
                else:
                    # a mistyped policy of an unregistered vehicle: there is nothing to fix it to
                    tally("policies of unregistered vehicles (must be left alone)", res, None)
    for ref, r in pol.items():
        p = plate_text.normalise(r[1])
        if ref not in typo_refs and p not in registry and gt["vehicles"].get(p, {}).get("registered") is False:
            tally("policies of unregistered vehicles (must be left alone)",
                  rr.resolve(AgencyRecord(plate=r[1], owner=r[2], chassis=r[3], description=r[4])), None)
    for key, anomalies in gt["police"].items():
        for a in anomalies:
            if a["anomaly"] == "typo" and key in police:
                r = police[key]
                res = rr.resolve(AgencyRecord(plate=r[0], description=r[1], colour=r[2]))
                tally("police plate typos" if a["true_plate"] in registry
                      else "police records of unregistered vehicles (must be left alone)", res,
                      a["true_plate"] if a["true_plate"] in registry else None)
    report = {"synthetic_test": dict(synth), "bands": model.report["bands"],
              "temperature": model.temperature,
              "real_injected_errors": {k: dict(v) for k, v in real.items()},
              "weights": model.weights_table()}
    print("  record scorer on real injected errors: " +
          "; ".join(f"{k}: {dict(v)}" for k, v in real.items()))
    return model, report


def ppjoin_report(registry, items, t=0.5):
    R = {it["id"]: recorded(it) for it in items if it["registered"] and recorded(it)}
    S = {p: p for p in registry}
    t0 = time.time()
    matches, stats = ppjoin(R, S, t)
    elapsed = time.time() - t0
    truth = {it["id"]: it["true_plate"] for it in items}
    found = {(r, s) for r, s, _ in matches}
    pc = sum(1 for r in R if (r, truth[r]) in found) / max(len(R), 1)
    t1 = time.time()
    rs = {k: set(measures.qgrams(v)) for k, v in R.items()}
    ss = {k: set(measures.qgrams(v)) for k, v in S.items()}
    naive = sum(1 for a in rs.values() for b in ss.values() if len(a & b) / len(a | b) >= t)
    stats.update({"threshold": t, "pair_completeness": round(pc, 4), "seconds": round(elapsed, 2),
                  "nested_loop_seconds": round(time.time() - t1, 2), "nested_loop_matches": naive,
                  "same_answer_as_nested_loops": naive == stats["matches"]})
    return stats


def _pct(x):
    return "—" if x is None else f"{x:.1%}"


KIND_LABELS = {"unregistered": "far from any registered plate", "near_miss": "near miss (1-2 edits)",
               "fleet_neighbour": "fleet neighbour (same series and model)", "junk": "not a plate"}


def write_markdown(r):
    L = []
    add = L.append
    d = r["data"]
    pr = r["protocol"]
    add("# Matcher evaluation\n")
    add(f"Generated by `python -m matching.train` on {r['built']}. {d['captures']} labelled captures "
        f"({d['registered']} of registered vehicles, {d['unregistered']} of unregistered vehicles or non-plates) "
        f"are split **by vehicle** into {pr['folds']} folds. In each of {pr['folds']} rounds one fold is the test set, "
        f"the next validation, the other three training, and everything learned (noisy channel, colour and make/model "
        f"models, every scorer) is learned again from that round's training vehicles. Every figure below pools the "
        f"{pr['folds']} test folds: **each capture is scored once, by models that never saw its vehicle**.\n")
    add("Unregistered captures by kind: " + ", ".join(f"{KIND_LABELS.get(k, k)} {v}" for k, v in d["by_kind"].items()
                                                     if k != "registered") + ".\n")
    add(f"A single OCR pass misread {d['misread_share']:.1%} of the registered vehicles' captures:\n")
    add("| Capture quality | Captures | Single-pass OCR exact |\n|---|---|---|")
    for q in ("good", "fair", "poor", "bad"):
        if q in d["by_quality"]:
            add(f"| {q} | {d['by_quality'][q]['captures']} | {d['by_quality'][q]['ocr_exact']:.1%} |")
    if r["measure_bakeoff"]:
        b0 = next(iter(r["measure_bakeoff"].values()))
        add("\n## 1. Each lecture measure on its own, ranking all registered plates\n")
        add(f"For each misread capture ({b0.get('misread', {}).get('n', 0)}), every registered plate is scored "
            f"against the recorded OCR text and ranked; ties count against the measure. A sample of "
            f"{b0.get('correct_sample', {}).get('n', 0)} correctly read captures checks that an exact reading ranks first.\n")
        add("| Measure | Top-1 misread | Top-5 misread | MRR misread | Top-1 misread near-twins | Top-1 correctly read |")
        add("|---|---|---|---|---|---|")
        for name, s in sorted(r["measure_bakeoff"].items(), key=lambda kv: -kv[1].get("misread", {}).get("top1", 0)):
            mis, tw, ok = s.get("misread", {}), s.get("twin_misread", {}), s.get("correct_sample", {})
            add(f"| {name} | {_pct(mis.get('top1'))} | {_pct(mis.get('top5'))} | {mis.get('mrr', 0):.3f} | "
                f"{_pct(tw.get('top1'))} | {_pct(ok.get('top1'))} |")
    c = r["candidate_generation"]["multi_pass"]
    add("\n## 2. Candidate generation (filter, then verify)\n")
    add(f"Pair completeness **{c['pair_completeness']:.2%}** ({c['missed']} of {c['reads']} true vehicles lost) with "
        f"{c['avg_candidates']} candidates per read on average (max {c['max_candidates']}): a reduction ratio of "
        f"{c['reduction_ratio']:.1%} against comparing every registered plate.\n")
    add("Share of reads whose true vehicle each channel proposed: " +
        ", ".join(f"{k} {v:.1%}" for k, v in c["true_vehicle_found_by_channel"].items()) + ".\n")
    add("## 3. Ways of combining the evidence, on the same test reads\n")
    f = r["combinations"]["f"]
    add(f"{f['n']} test reads: {f['n_registered']} of registered vehicles ({f['n_misread']} misread, "
        f"{f['n_twin']} of near-twins) and {f['n_unregistered']} that no registered vehicle produced.\n")
    add("| | Approach | Top-1 registered | Top-1 misread | Top-1 near-twin | Unregistered not attributed | "
        "Fleet neighbours not attributed | Auto | Review | Abstain | Wrong autos | Cost/read (sd over folds) | "
        "Cost vs final, 95% interval | ECE |")
    add("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for k, s in r["combinations"].items():
        vs = s.get("versus_final")
        vs_txt = "—" if not vs else f"{vs['mean']:+.3f} [{vs['lo']:+.3f}, {vs['hi']:+.3f}]"
        fleet = (s.get("not_attributed_by_kind") or {}).get("fleet_neighbour")
        add(f"| {k} | {s['name']} | {_pct(s['top1_registered'])} | {_pct(s['top1_misread'])} | {_pct(s['top1_twin'])} | "
            f"{_pct(s['unregistered_not_attributed'])} | {_pct(fleet)} | {_pct(s['auto_share'])} | "
            f"{_pct(s['review_share'])} | {_pct(s['abstain_share'])} | {s['wrong_auto']} | "
            f"{s['expected_cost_per_read']:.3f} ({s['cost_sd']:.3f}) | {vs_txt} | "
            f"{s['ece'] if s['ece'] is not None else '—'} |")
    add(f"\nCosts per read: wrong automatic attribution {r['costs']['wrong_auto']:g}, review "
        f"{r['costs']['review']:g}, missed vehicle {r['costs']['missed']:g}. A positive difference means the "
        f"approach costs more than the final model; the interval comes from 2000 bootstrap resamples of vehicles.\n")
    st = r.get("stress") or {}
    if st:
        add("## 4. Stress tests: where the plate alone cannot decide\n")
        for key, v in st.items():
            add(f"**{v['what'][0].upper() + v['what'][1:]}** ({v['cases']} reads)\n")
            add("| | Approach | Top-1 (ties count as wrong) | Wrong automatic attributions | Sent to review |")
            add("|---|---|---|---|---|")
            for m, x in v["models"].items():
                name = r["combinations"].get(m, {}).get("name", m)
                add(f"| {m} | {name} | {_pct(x['top1'])} | {x['wrong_auto']} | {_pct(x['review_share'])} |")
            add("")
    tq = r.get("typed_queries") or {}
    if tq:
        add("**Plates typed with keyboard errors** (ranking the whole registry)\n")
        add("| Channel | Top-1 | Top-5 |\n|---|---|---|")
        for k, v in tq.items():
            add(f"| {k} | {_pct(v['top1'])} | {_pct(v['top5'])} |")
        add("")
    fm = r["final_model"]
    add("## 5. The deployed model\n")
    dep = pr["deployed"]
    add(f"Fitted on {dep['train']} captures and validated on {dep['validation']}. Regularisation chosen on "
        f"validation likelihood: L2 {fm['l2']} (searched " + ", ".join(str(x["l2"]) for x in fm.get("l2_search") or []) +
        f"); temperature {fm['temperature']:.2f}.\n")
    add("| Decision policy (pooled test reads) | τ auto | τ abstain (P none) | Auto | Review | Abstain | Auto precision | Wrong autos | Cost/read |")
    add("|---|---|---|---|---|---|---|---|---|")
    for name, s in fm["policies"].items():
        add(f"| {name} | {s['tau_auto']} | {s['tau_none']} | {_pct(s['auto_share'])} | {_pct(s['review_share'])} | "
            f"{_pct(s['abstain_share'])} | {_pct(s['auto_precision'])} | {s['wrong_auto']} | {s['expected_cost_per_read']} |")
    add("\nLearned weights (standardised features):\n")
    add("| Feature | Weight |\n|---|---|")
    for w in fm["weights"]:
        add(f"| {w['feature']} | {w['weight']:+.3f} |")
    add("\nLevenshtein, TF-IDF cosine and bigram Jaccard measure nearly the same thing, so their weights offset "
        "each other and one can come out negative: only their combined effect is meaningful. What each group of "
        "features adds is measured by the ablations in section 3 (b: the noisy channel alone; d: all string "
        "measures; e and f: with context).\n")
    wrong = r["combinations"]["f"].get("wrong_autos") or []
    if wrong:
        add(f"**Every wrong automatic attribution of the final model** ({len(wrong)} of "
            f"{r['combinations']['f']['n']} test reads):\n")
        add("| Capture | Kind | True plate | OCR passes | Camera saw | Attributed to | P |")
        add("|---|---|---|---|---|---|---|")
        for w in wrong:
            add(f"| {w['capture']} | {w['kind'].replace('_', ' ')} | {w['true_plate']} | "
                f"{', '.join(w['passes'])} | {' '.join(x for x in w['seen'] if x and x != 'UNKNOWN')} | "
                f"{w['attributed_to']} | {w['p']} |")
        add("")
    rr = r["record_repair"]
    add("\n## 6. Agency records whose plate matches no registered vehicle\n")
    add("| Records | Count | Auto-fixed correctly | Auto-fixed wrongly | Review, truth ranked first | Other review | "
        "Left alone |")
    add("|---|---|---|---|---|---|---|")
    for k, v in rr["real_injected_errors"].items():
        add(f"| {k} | {v.get('records', 0)} | {v.get('auto_correct', 0)} | {v.get('auto_wrong', 0)} | "
            f"{v.get('review_truth_first', 0)} | {v.get('review', 0)} | {v.get('left_alone', 0) + v.get('abstained', 0)} |")
    p = r["ppjoin"]
    add("\n## 7. PPJoin batch join (every registered vehicle's captures against the registry)\n")
    add(f"Jaccard ≥ {p['threshold']} on padded bigrams: {p['verified']} pairs verified instead of {p['pairs_all']} "
        f"(reduction {p['reduction_ratio']:.2%}); the same {p['matches']} matches as nested loops: "
        f"{p['same_answer_as_nested_loops']}; true vehicle among the matches for {p['pair_completeness']:.1%} of reads; "
        f"{p['seconds']}s against {p['nested_loop_seconds']}s.\n")
    with open(os.path.join(MODELS, "EVALUATION.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")


if __name__ == "__main__":
    main(sys.argv[1:])
