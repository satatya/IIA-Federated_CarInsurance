"""
Train the matcher and measure every alternative.

    python -m matching.train               (from the mediator folder)
    python -m matching.train --limit 600   (quick check on a subset)

Writes under models/:

- the OCR and typing noisy channels
- the colour model
- the read and record scorers
- eval_report.json and EVALUATION.md

Every number the UI and the report quote comes from here.

Protocol (lecture p82-83):

- Captures are split by vehicle: 60% train, 20% validation, 20% test.
- Models are fitted on train. Temperature and decision bands are set on
  validation. All reported figures come from test vehicles only.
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

def split_of(plate: str) -> str:
    """Entity-disjoint split: every capture of a vehicle lands on the same side."""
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


def metrics(rows: List[Dict], probabilistic: bool = True) -> Dict:
    """rows: dicts with band, correct (top is the true vehicle), none, p_top, item."""
    n = max(len(rows), 1)
    reg = [r for r in rows if not r["none"]]
    unreg = [r for r in rows if r["none"]]
    mis = [r for r in reg if recorded(r["item"]) != r["item"]["true_plate"]]
    twins = [r for r in reg if r["item"].get("twin")]
    bands = Counter(r["band"] for r in rows)
    autos = [r for r in rows if r["band"] == BAND_AUTO]
    cost = sum(outcome_cost(r["band"], r["correct"], r["none"]) for r in rows)

    def share(sub, f):
        return round(sum(1 for r in sub if f(r)) / len(sub), 4) if sub else None

    return {
        "n": len(rows), "n_registered": len(reg), "n_unregistered": len(unreg),
        "n_misread": len(mis), "n_twin": len(twins),
        "top1_registered": share(reg, lambda r: r["correct"]),
        "top1_misread": share(mis, lambda r: r["correct"]),
        "top1_twin": share(twins, lambda r: r["correct"]),
        "unregistered_not_attributed": share(unreg, lambda r: r["band"] != BAND_AUTO),
        "unregistered_abstained": share(unreg, lambda r: r["band"] == BAND_ABSTAIN),
        "auto_share": round(bands[BAND_AUTO] / n, 4),
        "review_share": round(bands[BAND_REVIEW] / n, 4),
        "abstain_share": round(bands[BAND_ABSTAIN] / n, 4),
        "auto_precision": share(autos, lambda r: r["correct"] and not r["none"]),
        "wrong_auto": sum(1 for r in autos if not (r["correct"] and not r["none"])),
        "expected_cost_per_read": round(cost / n, 4),
        "ece": ece([r["p_top"] for r in rows], [r["correct"] and not r["none"] for r in rows])
        if probabilistic else None,
    }


# ---- conditional logit -------------------------------------------------

def fit_logit(train_ex, val_ex, names, none_names, min_temperature: float = 0.05) -> ConditionalLogit:
    model = ConditionalLogit(names, none_names)
    model.fit([(e["F"], e["g"], e["target"]) for e in train_ex if e["found"]])
    model.fit_temperature([(e["F"], e["g"], e["target"]) for e in val_ex if e["found"]], min_t=min_temperature)
    outcomes = []
    for e in val_ex:
        i, p_top, p_none, _ = model.decide_probs(model.probabilities(e["F"], e["g"]))
        outcomes.append((p_top, p_none, i >= 0 and e["plates"][i] == e["truth"], e["truth"] is None))
    model.report["bands"] = model.choose_bands(outcomes)
    model.report["trained_on"] = sum(1 for e in train_ex if e["found"])
    if model.temperature <= 0.06 or model.temperature >= 3.9:
        print(f"    note: temperature {model.temperature:.2f} is at the edge of its range for "
              f"{len(names)}-feature model; validation may be too easy")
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
    return [dict(r, band=band_single(r["s"], hi, lo), p_top=max(r["s"], 0.0) if probabilistic else 0.0)
            for r in rows]


# ======================================================================
# Main
# ======================================================================

def main(argv=None):
    ap = argparse.ArgumentParser(description="Train and evaluate the plate matcher")
    ap.add_argument("--limit", type=int, default=0, help="use only the first N captures (quick check)")
    ap.add_argument("--skip-bakeoff", action="store_true", help="skip ranking the whole registry per measure")
    args = ap.parse_args(argv or [])
    t_start = time.time()
    rng = random.Random(5)

    registry = load_registry()
    dataset = _load("match_dataset.json")
    typed = _load("typed_queries.json")
    with open(os.path.join(HERE, "ground_truth.json")) as fh:
        gt = json.load(fh)
    if args.limit:
        dataset = dataset[: args.limit]
    twin_plates = {p for pair in gt["twins"] for p in pair}
    true_colour = {p: v["colour"] for p, v in gt["vehicles"].items()}
    for it in dataset:
        # "registered" means: the vehicle is in the register the matcher searches
        it["registered"] = it["true_plate"] in registry
        it["twin"] = it["true_plate"] in twin_plates

    by_split = defaultdict(list)
    for it in dataset:
        by_split[split_of(it["true_plate"])].append(it)
    print(f"  registry {len(registry)} vehicles; captures train/val/test = "
          f"{len(by_split['train'])}/{len(by_split['val'])}/{len(by_split['test'])} (split by vehicle)")

    # ---- the noise models -----------------------------------------------
    # NoisyChannel.fit takes (truth, observed) pairs
    ocr_pairs = [(it["true_plate"], plate_text.normalise(p["text"]) or "")
                 for it in by_split["train"] for p in it["ocr_passes"]["passes"]]
    channel = NoisyChannel("ocr").fit(ocr_pairs)
    typing = NoisyChannel("typing").fit(
        [(q["true_plate"], q["typed"]) for q in typed if split_of(q["true_plate"]) == "train"])
    colour_model = context.ColourModel().fit(
        [(true_colour.get(it["true_plate"]), it["seen_colour"]) for it in by_split["train"]
         if it["true_plate"] in true_colour])
    # what the camera's make/model/type classification is worth: the same vehicle
    # (positives) against another registered vehicle (negatives), training vehicles only
    plates_all = sorted(registry)
    pos, neg = [], []
    for it in by_split["train"]:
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
    print(f"  noisy channels: OCR on {channel.trained_on} pass readings, typing on "
          f"{typing.trained_on} typed plates; colour model on {colour_model.trained_on} sightings; "
          f"make/model ratios: " + ", ".join(f"{k} {v:+.2f}" for k, v in vehicle_model.model_llr.items()))

    # ---- featurise every capture once, multi-pass and single-pass -------
    resolver = Resolver(registry, channel, colour_model, ConditionalLogit(READ_FEATURES, NONE_FEATURES),
                        vehicle_model=vehicle_model)
    t0 = time.time()
    ex = {s: featurise_all(resolver, by_split[s], True) for s in ("train", "val", "test")}
    ex1 = {s: featurise_all(resolver, by_split[s], False) for s in ("train", "val", "test")}
    print(f"  featurised {len(dataset)} captures twice in {time.time() - t0:.0f}s")

    # ---- combinations ----------------------------------------------------
    combos = {}
    col = {n: i for i, n in enumerate(READ_FEATURES)}
    string_cols = [col[n] for n in ("plate_ll", "lev_sim", "tfidf_cos", "jaccard2", "exact", "lookalike")]

    final = fit_logit(ex["train"], ex["val"], READ_FEATURES, NONE_FEATURES)
    combos["f"] = ("Conditional logit, context + multi-pass OCR (final)",
                   metrics(logit_rows(final, ex["test"])))

    m_e = fit_logit(ex1["train"], ex1["val"], READ_FEATURES, NONE_FEATURES)
    combos["e"] = ("Conditional logit, context, single OCR pass", metrics(logit_rows(m_e, ex1["test"])))

    # the string-only ablation must not see context through the none option either
    none_string = [i for i, n in enumerate(NONE_FEATURES) if n != "best_ctx"]
    sx = {s: with_columns(ex[s], string_cols, none_string) for s in ex}
    m_d = fit_logit(sx["train"], sx["val"], [READ_FEATURES[i] for i in string_cols],
                    [NONE_FEATURES[i] for i in none_string])
    combos["d"] = ("Conditional logit, string features only (no context)", metrics(logit_rows(m_d, sx["test"])))

    nc = {s: with_columns(ex1[s], [col["plate_ll"]], [0]) for s in ex1}
    m_b = fit_logit(nc["train"], nc["val"], ["plate_ll"], ["const"])
    combos["b"] = ("Learned noisy channel alone (softmax + threshold)", metrics(logit_rows(m_b, nc["test"])))

    combos["a"] = best_single_measure(resolver, ex1)
    combos["c"] = fellegi_sunter(ex)
    gb = gbdt(ex)
    if gb:
        combos["g"] = gb
    for k in sorted(combos):
        name, m = combos[k]
        print(f"    ({k}) {name:<56} top-1 {m['top1_registered']:.1%}  misread {m['top1_misread'] or 0:.1%}  "
              f"twins {m['top1_twin'] or 0:.1%}  cost/read {m['expected_cost_per_read']}")

    # ---- the final model under other band policies -----------------------
    policies = {
        "tuned on validation (deployed)": (final.tau_auto, final.tau_none),
        "Bayes thresholds from the costs": bayes_bands(),
        "lecture p81 example (0.98 / 0.70)": (0.98, 0.70),
    }
    policy_report = {k: dict(metrics(logit_rows(final, ex["test"], tau=v)), tau_auto=round(v[0], 4),
                             tau_none=round(v[1], 4)) for k, v in policies.items()}

    # ---- stress tests: where string evidence runs out ---------------------
    stress = {
        "occluded_twin": occlusion_stress(resolver, {"d": (m_d, string_cols, none_string), "f": (final, None)},
                                          by_split["test"], gt, registry),
        "heavy_noise": heavy_noise_stress(resolver, {"b": (m_b, [col["plate_ll"]], [0]),
                                                     "d": (m_d, string_cols, none_string),
                                                     "f": (final, None, None)},
                                          by_split["test"], registry, rng),
    }
    for k, v in stress.items():
        print(f"  stress {k}: " + "; ".join(f"{m}: top-1 {r['top1']:.1%}, wrong autos {r['wrong_auto']}"
                                              for m, r in v["models"].items()))

    # ---- candidate generation ---------------------------------------------
    cand = {"multi_pass": candidate_report(ex["test"], len(registry)),
            "single_pass": candidate_report(ex1["test"], len(registry))}
    print(f"  candidates: pair completeness {cand['multi_pass']['pair_completeness']:.2%} with "
          f"{cand['multi_pass']['avg_candidates']} per read (reduction {cand['multi_pass']['reduction_ratio']:.1%})")

    # ---- measure bake-off over the whole registry -------------------------
    bake = {} if args.skip_bakeoff else measure_bakeoff(registry, channel, resolver.index, by_split["test"])
    typed_eval = typed_channel_eval(registry, channel, typing,
                                    [q for q in typed if split_of(q["true_plate"]) == "test"])

    # ---- agency-record scorer ---------------------------------------------
    record_model, record_report = train_record_scorer(registry, typing, gt, rng)

    # ---- PPJoin ------------------------------------------------------------
    pp = ppjoin_report(registry, by_split["test"])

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
        "costs": COSTS,
        "data": {"registry": len(registry), "captures": len(dataset),
                 "split": {s: len(v) for s, v in by_split.items()},
                 "test_registered": sum(1 for it in by_split["test"] if it["registered"]),
                 "test_unregistered": sum(1 for it in by_split["test"] if not it["registered"]),
                 "misread_share": round(sum(1 for d in dataset if recorded(d) != d["true_plate"])
                                        / max(len(dataset), 1), 4),
                 "by_quality": quality_table(dataset)},
        "vehicle_model": vehicle_model.to_json(),
        "noisy_channel": {"trained_on": channel.trained_on, "top_confusions": channel.top_confusions(12),
                          "typing_trained_on": typing.trained_on, "typing_top": typing.top_confusions(8)},
        "measure_bakeoff": bake,
        "candidate_generation": cand,
        "stress": stress,
        "typed_queries": typed_eval,
        "combinations": {k: {"name": n, **m} for k, (n, m) in sorted(combos.items())},
        "final_model": {"weights": final.weights_table(), "temperature": final.temperature,
                        "bands": final.report.get("bands"), "policies": policy_report},
        "record_repair": record_report,
        "ppjoin": pp,
        "seconds": round(time.time() - t_start, 1),
    }
    with open(os.path.join(MODELS, "eval_report.json"), "w") as fh:
        json.dump(report, fh, indent=1, default=str)
    write_markdown(report)
    f = report["combinations"]["f"]
    print(f"  wrote models/ in {report['seconds']}s. Final model on test vehicles: top-1 "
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


def measure_bakeoff(registry, channel, index, items):
    """Rank the whole registry for each test capture's recorded OCR text."""
    plates = sorted(registry)
    fns = dict(measures.MEASURES)
    fns["TF-IDF cosine (2-grams)"] = index.cosine
    fns["Learned noisy channel"] = lambda q, p: -channel.cost(q, p)
    tests = [it for it in items if it["registered"] and recorded(it)]
    out = {}
    for name, fn in fns.items():
        acc = {k: [0, 0, 0.0, 0] for k in ("all", "misread", "twin")}
        t0 = time.time()
        for it in tests:
            q, truth = recorded(it), it["true_plate"]
            scores = {p: fn(q, p) for p in plates}
            ts = scores[truth]
            rank = 1 + sum(1 for p, s in scores.items() if p != truth and s >= ts)   # ties count against
            for key, cond in (("all", True), ("misread", q != truth), ("twin", it["twin"])):
                if cond:
                    a = acc[key]
                    a[0] += rank == 1
                    a[1] += rank <= 5
                    a[2] += 1.0 / rank
                    a[3] += 1
        out[name] = {k: {"top1": round(a / n, 4), "top5": round(b / n, 4), "mrr": round(c / n, 4), "n": n}
                     for k, (a, b, c, n) in acc.items() if n}
        out[name]["seconds"] = round(time.time() - t0, 1)
        print(f"    bake-off {name:<26} top-1 all {out[name]['all']['top1']:.1%}  misread "
              f"{out[name].get('misread', {}).get('top1', 0):.1%}  twins {out[name].get('twin', {}).get('top1', 0):.1%}")
    return out


def _evaluate_reads(resolver, reads_truths, models):
    """Resolve hand-made reads with several fitted models; strict top-1 and decisions."""
    out = {}
    feats = []
    for read, truth in reads_truths:
        hyps, plates, F, g, ev, _ = resolver.featurise(read)
        feats.append((plates, F, g, truth))
    for name, spec in models.items():
        model, cols = spec[0], spec[1]
        gcols = spec[2] if len(spec) > 2 else None
        ok = wrong_auto = review = n = 0
        for plates, F, g, truth in feats:
            Fm = F[:, cols] if (cols is not None and len(F)) else (np.zeros((0, len(cols))) if cols is not None else F)
            gm = g[gcols] if gcols is not None else g
            p = model.probabilities(Fm, gm)
            i, p_top, p_none, band = model.decide_probs(p)
            top = plates[i] if i >= 0 else None
            good = top == truth and _unique_max(p[:-1])
            ok += good
            wrong_auto += band == BAND_AUTO and not good
            review += band == BAND_REVIEW
            n += 1
        out[name] = {"n": n, "top1": round(ok / max(n, 1), 4), "wrong_auto": wrong_auto,
                     "review_share": round(review / max(n, 1), 4)}
    return out


def occlusion_stress(resolver, models, items, gt, registry):
    """
    Near-twin plates differ in one character. Hide exactly that character and
    the read is equally close to both plates, so only the camera's colour, make
    and model can say which vehicle passed. Each case uses a real test capture
    of the true vehicle for its context.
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
        cases.append((read, truth))
    same_colour = sum(1 for it in items if partner.get(it["true_plate"]) and
                      context.colour_family(registry[it["true_plate"]]["colour"]) ==
                      context.colour_family(registry[partner[it["true_plate"]]]["colour"]))
    return {"cases": len(cases), "same_colour_pairs_cases": same_colour,
            "what": "the character that separates two registered near-twin plates is unreadable",
            "models": _evaluate_reads(resolver, cases, models)}


def heavy_noise_stress(resolver, models, items, registry, rng):
    """Two extra OCR-style errors (lookalike swap or dropped character) on each read."""
    import plate as plate_util
    look = {"0": "OD", "O": "0D", "D": "0O", "1": "IL", "I": "1L", "L": "1I", "8": "B", "B": "8",
            "5": "S", "S": "5", "2": "Z", "Z": "2", "6": "G", "G": "6", "4": "A", "A": "4", "7": "T",
            "T": "7"}
    cases = []
    for it in items:
        if not it["registered"]:
            continue
        text = recorded(it) or it["true_plate"]
        for _ in range(2):
            i = rng.randrange(len(text))
            if text[i] in look and rng.random() < 0.7:
                text = text[:i] + rng.choice(look[text[i]]) + text[i + 1:]
            else:
                text = text[:i] + text[i + 1:]
        read = Read(texts=[(text, 0.5, "noisy")], seen_colour=it.get("seen_colour"),
                    seen_make=it.get("seen_make"), seen_model=it.get("seen_model"),
                    seen_type=it.get("seen_type"), read_score=0.5)
        cases.append((read, it["true_plate"]))
    return {"cases": len(cases), "what": "two extra OCR-style errors added to every registered test read",
            "models": _evaluate_reads(resolver, cases, models)}


def typed_channel_eval(registry, ocr, typing, queries):
    """Typed plates (keyboard noise): which channel ranks the whole registry best."""
    from matching.noisy_channel import MixtureChannel
    plates = sorted(registry)
    channels = {"OCR channel": ocr, "Typing channel": typing, "Mixture (used for typed search)":
                MixtureChannel([ocr, typing])}
    out = {}
    qs = [q for q in queries if q["true_plate"] in registry][:150]
    for name, ch in channels.items():
        top1 = top5 = 0
        for q in qs:
            scores = {p: -ch.cost(q["typed"], p) for p in plates}
            ts = scores[q["true_plate"]]
            rank = 1 + sum(1 for p, v in scores.items() if p != q["true_plate"] and v >= ts)
            top1 += rank == 1
            top5 += rank <= 5
        out[name] = {"n": len(qs), "top1": round(top1 / max(len(qs), 1), 4),
                     "top5": round(top5 / max(len(qs), 1), 4)}
    print("  typed queries: " + "; ".join(f"{k} top-1 {v['top1']:.1%}" for k, v in out.items()))
    return out


def best_single_measure(resolver, ex1):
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
    rows = apply_single(score_rows(ex1["test"], score), hi, lo, probabilistic=True)
    m = metrics(rows)
    m.update({"measure": name, "threshold_auto": round(hi, 4), "threshold_abstain": round(lo, 4)})
    return f"Best single measure + two thresholds ({name})", m


def fellegi_sunter(ex):
    """Naive Bayes over binned features: weight = sum of log(m/u) (lecture p5)."""
    names = READ_FEATURES
    pooled = np.vstack([e["F"] for e in ex["train"] if len(e["F"])])
    edges = [np.unique(np.quantile(pooled[:, i], [0.2, 0.4, 0.6, 0.8])) for i in range(len(names))]
    nb = [len(ed) + 1 for ed in edges]
    m = [np.ones(k) for k in nb]
    u = [np.ones(k) for k in nb]
    for e in ex["train"]:
        for r in range(len(e["F"])):
            tgt = m if r == e["target"] else u
            for i in range(len(names)):
                tgt[i][int(np.searchsorted(edges[i], e["F"][r, i]))] += 1
    w = [np.log((m[i] / m[i].sum()) / (u[i] / u[i].sum())) for i in range(len(names))]

    def score(e, j):
        return float(sum(w[i][int(np.searchsorted(edges[i], e["F"][j, i]))] for i in range(len(names))))
    hi, lo = tune_single(score_rows(ex["val"], score))
    rows = apply_single(score_rows(ex["test"], score), hi, lo)
    res = metrics(rows, probabilistic=False)
    res.update({"threshold_link": round(hi, 3), "threshold_nonlink": round(lo, 3)})
    return "Fellegi-Sunter (binned m/u weights, two thresholds)", res


def gbdt(ex):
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
    rows = apply_single(score_rows(ex["test"], score), hi, lo, probabilistic=True)
    res = metrics(rows)
    res.update({"threshold_auto": round(hi, 4), "threshold_abstain": round(lo, 4)})
    return "Gradient-boosted trees + isotonic calibration (pairwise)", res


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
    model = fit_logit(tr[:cut], tr[cut:], RECORD_FEATURES, RECORD_NONE, min_temperature=0.25)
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


def write_markdown(r):
    L = []
    add = L.append
    d = r["data"]
    add("# Matcher evaluation\n")
    add(f"Generated by `python -m matching.train` on {r['built']}. Captures are split by vehicle "
        f"(train/validation/test {d['split'].get('train', 0)}/{d['split'].get('val', 0)}/{d['split'].get('test', 0)}); "
        f"every figure below is on **test vehicles the models never saw**: {d['test_registered']} captures of "
        f"registered vehicles and {d['test_unregistered']} of unregistered ones.\n")
    add(f"The OCR misread {d['misread_share']:.1%} of all {d['captures']} captures in a single pass:\n")
    add("| Capture quality | Captures | Single-pass OCR exact |\n|---|---|---|")
    for q in ("good", "fair", "poor", "bad"):
        if q in d["by_quality"]:
            add(f"| {q} | {d['by_quality'][q]['captures']} | {d['by_quality'][q]['ocr_exact']:.1%} |")
    if r["measure_bakeoff"]:
        add("\n## 1. Each lecture measure on its own, ranking all registered plates\n")
        add("Top-1 is the share of captures where the true vehicle ranks first (ties count against the measure).\n")
        add("| Measure | Top-1 all | Top-1 misread | Top-5 misread | MRR misread | Top-1 near-twins |")
        add("|---|---|---|---|---|---|")
        for name, s in sorted(r["measure_bakeoff"].items(), key=lambda kv: -kv[1].get("misread", {}).get("top1", 0)):
            mis, tw = s.get("misread", {}), s.get("twin", {})
            add(f"| {name} | {_pct(s['all']['top1'])} | {_pct(mis.get('top1'))} | {_pct(mis.get('top5'))} | "
                f"{mis.get('mrr', 0):.3f} | {_pct(tw.get('top1'))} |")
    st = r.get("stress") or {}
    if st:
        add("\n## Stress tests: where the plate alone cannot decide\n")
        names = {"b": "noisy channel alone", "d": "logit, string features only", "f": "final (context + multi-pass)"}
        for key, title in (("occluded_twin", "The one character separating two registered near-twins is unreadable"),
                           ("heavy_noise", "Two extra OCR-style errors on every registered read")):
            if key not in st:
                continue
            add(f"**{title}** ({st[key]['cases']} reads)\n")
            add("| Model | Top-1 (ties count as wrong) | Wrong automatic attributions | Sent to review |")
            add("|---|---|---|---|")
            for m, v in st[key]["models"].items():
                add(f"| {names.get(m, m)} | {_pct(v['top1'])} | {v['wrong_auto']} | {_pct(v['review_share'])} |")
            add("")
    tq = r.get("typed_queries") or {}
    if tq:
        add("**Typed plates with keyboard errors** (ranking the whole registry)\n")
        add("| Channel | Top-1 | Top-5 |\n|---|---|---|")
        for k, v in tq.items():
            add(f"| {k} | {_pct(v['top1'])} | {_pct(v['top5'])} |")
        add("")
    c = r["candidate_generation"]["multi_pass"]
    add("\n## 2. Candidate generation (filter, then verify)\n")
    add(f"Pair completeness **{c['pair_completeness']:.2%}** ({c['missed']} of {c['reads']} true vehicles lost) with "
        f"{c['avg_candidates']} candidates per read on average (max {c['max_candidates']}): a reduction ratio of "
        f"{c['reduction_ratio']:.1%} against comparing every registered plate.\n")
    add("Share of reads whose true vehicle each channel proposed: " +
        ", ".join(f"{k} {v:.1%}" for k, v in c["true_vehicle_found_by_channel"].items()) + ".\n")
    add("## 3. Ways of combining the evidence, same test captures\n")
    add("| | Approach | Top-1 registered | Top-1 misread | Top-1 near-twin | Unregistered not attributed | "
        "Auto | Review | Abstain | Auto precision | Wrong autos | Cost/read | ECE |")
    add("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for k, s in r["combinations"].items():
        add(f"| {k} | {s['name']} | {_pct(s['top1_registered'])} | {_pct(s['top1_misread'])} | {_pct(s['top1_twin'])} | "
            f"{_pct(s['unregistered_not_attributed'])} | {_pct(s['auto_share'])} | {_pct(s['review_share'])} | "
            f"{_pct(s['abstain_share'])} | {_pct(s['auto_precision'])} | {s['wrong_auto']} | "
            f"{s['expected_cost_per_read']} | {s['ece'] if s['ece'] is not None else '—'} |")
    add(f"\nCosts per read: wrong automatic attribution {r['costs']['wrong_auto']:g}, review "
        f"{r['costs']['review']:g}, missed vehicle {r['costs']['missed']:g}.\n")
    fm = r["final_model"]
    add("### Final model: decision policy\n")
    add("| Policy | τ auto | τ abstain (P none) | Auto | Review | Abstain | Auto precision | Cost/read |")
    add("|---|---|---|---|---|---|---|---|")
    for name, s in fm["policies"].items():
        add(f"| {name} | {s['tau_auto']} | {s['tau_none']} | {_pct(s['auto_share'])} | {_pct(s['review_share'])} | "
            f"{_pct(s['abstain_share'])} | {_pct(s['auto_precision'])} | {s['expected_cost_per_read']} |")
    add(f"\nTemperature {fm['temperature']:.2f}. Learned weights (standardised features):\n")
    add("| Feature | Weight |\n|---|---|")
    for w in fm["weights"]:
        add(f"| {w['feature']} | {w['weight']:+.3f} |")
    rr = r["record_repair"]
    add("\n## 4. Agency records whose plate matches no registered vehicle\n")
    add("| Records | Count | Auto-fixed correctly | Auto-fixed wrongly | Review, truth ranked first | Other review | "
        "Left alone |")
    add("|---|---|---|---|---|---|---|")
    for k, v in rr["real_injected_errors"].items():
        add(f"| {k} | {v.get('records', 0)} | {v.get('auto_correct', 0)} | {v.get('auto_wrong', 0)} | "
            f"{v.get('review_truth_first', 0)} | {v.get('review', 0)} | {v.get('left_alone', 0) + v.get('abstained', 0)} |")
    p = r["ppjoin"]
    add("\n## 5. PPJoin batch join (all test captures against the registry)\n")
    add(f"Jaccard ≥ {p['threshold']} on padded bigrams: {p['verified']} pairs verified instead of {p['pairs_all']} "
        f"(reduction {p['reduction_ratio']:.2%}); the same {p['matches']} matches as nested loops: "
        f"{p['same_answer_as_nested_loops']}; true vehicle among the matches for {p['pair_completeness']:.1%} of reads; "
        f"{p['seconds']}s against {p['nested_loop_seconds']}s.\n")
    with open(os.path.join(MODELS, "EVALUATION.md"), "w") as fh:
        fh.write("\n".join(L) + "\n")


if __name__ == "__main__":
    main(sys.argv[1:])
