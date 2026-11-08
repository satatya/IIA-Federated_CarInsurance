"""
Entity matching and relationship discovery across the accumulated context (Week 9).

The rows the nodes return describe people and vehicles in each agency's own
words. Before anything is shown, those records are resolved into entities:

* blocking: only records that share a phone number, a surname block or a
  vehicle are compared, never all pairs;
* priority-ordered rules, highest specificity first, each decision carrying
  the id of the rule that made it (the lecture's R1-R4):

      P1  same mobile number and names agree (>= 0.80)         -> MATCH
      P2  dates of birth / ages contradict by more than 2 years -> NON-MATCH
      P3  tied to the same vehicle at the same time, names
          agree (>= 0.75)                                       -> MATCH
      P4  names disagree (< 0.60) and nothing else is shared    -> NON-MATCH
      FS  otherwise Fellegi-Sunter: W = sum of log2(m/u) on agreement and
          log2((1-m)/(1-u)) on disagreement; W >= T_U match, W <= T_L
          non-match, in between "possible match" left for review;

* clustering: matches are merged transitively into clusters, each with a
  canonical profile (a golden record) built by survivorship rules;
* relationship discovery: OWNS, INSURED_BY, CLAIMED, REPORTED, INVOLVED_IN,
  CHALLANED, SEEN_AT, INSPECTED, FINANCED_BY between the resolved entities.

The m and u probabilities are estimated from the ground truth of a training
half of the people (evaluate.py) and stored in FS_PARAMS; the values below are
the fitted ones, rounded.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import date
from typing import Dict, List, Optional, Tuple

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "node_template"))

from matching import plate_text                       # noqa: E402

from . import rdr                                      # noqa: E402

# m = P(agree | same person), u = P(agree | different people), fitted on the
# training half of the people in gt_phase3.json (see evaluate.fit_fs).
FS_PARAMS = {
    "name":     {"m": 0.88, "u": 0.004},
    "phone":    {"m": 0.80, "u": 0.0005},
    "dob":      {"m": 0.88, "u": 0.004},
    "address":  {"m": 0.80, "u": 0.02},
    "email":    {"m": 0.70, "u": 0.0005},
    "relative": {"m": 0.55, "u": 0.004},
}
T_UPPER, T_LOWER = 6.0, 0.0

_FITTED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fs_params.json")
if os.path.exists(_FITTED):                      # written by evaluate.fit_fs from the training half
    try:
        import json as _json
        with open(_FITTED) as _fh:
            _fit = _json.load(_fh)
        FS_PARAMS.update({k: v for k, v in _fit.get("params", {}).items() if k in FS_PARAMS})
        T_UPPER, T_LOWER = _fit.get("t_upper", T_UPPER), _fit.get("t_lower", T_LOWER)
    except Exception:                            # noqa: BLE001
        pass


def _name_sim(a: str, b: str) -> float:
    # the node's comparator, so mediator and node agree on what "similar" is
    from context_engine import name_similarity
    return name_similarity(a or "", b or "")


def _phone(v) -> Optional[str]:
    d = re.sub(r"\D", "", str(v or ""))
    if len(d) < 10:
        return None
    d = d[-10:]
    return d if d[0] in "6789" else None


def _years_between(d1: str, ref: date) -> Optional[float]:
    try:
        d = date.fromisoformat(str(d1)[:10])
    except ValueError:
        return None
    return (ref - d).days / 365.25


# ======================================================================
# Records
# ======================================================================
def person_records(store: Dict, ref: date) -> List[Dict]:
    """Every person-like row in the context, in one shape."""
    out = []
    for item in store.values():
        node, table, d = item["node"], item["table"], item["data"]
        rec = None
        if node == "rto" and table == "owner":
            rec = {"name": d.get("full_name"), "phone": _phone(d.get("mobile_no")), "dob": d.get("date_of_birth"),
                   "email": (d.get("email") or "").lower() or None, "address": d.get("permanent_address"),
                   "relative": d.get("relative_name"), "id": d.get("owner_id")}
        elif node == "insurance" and table == "policyholder":
            rec = {"name": d.get("holder_name"), "phone": _phone(d.get("contact_no")), "dob": d.get("date_of_birth"),
                   "email": (d.get("email_id") or "").lower() or None, "address": d.get("correspondence_address"),
                   "relative": None, "id": d.get("holder_ref")}
        elif node == "police" and table == "person":
            rel = re.sub(r"^[SDWC]/[Oo]\s*", "", d.get("relative_name") or "").strip() or None
            rec = {"name": d.get("person_name"), "phone": _phone(d.get("phone")), "dob": None, "age": d.get("age"),
                   "email": None, "address": d.get("residence"), "relative": rel, "id": d.get("person_id")}
        if rec and rec["name"]:
            rec.update({"node": node, "table": table, "key": f"{node}.{table}:{rec['id']}", "score": item["score"]})
            rec["addr"] = rdr.elementise_address(rec["address"])["fields"] if rec.get("address") else {}
            out.append(rec)
    return out


def vehicles_of_person(store: Dict) -> Dict[str, set]:
    """record key -> plates that record is tied to, through the rows the nodes returned."""
    ties = defaultdict(set)
    policies = {i["data"].get("policy_ref"): i["data"] for i in store.values()
                if i["node"] == "insurance" and i["table"] == "motor_policy"}
    fir_plates = defaultdict(set)
    for i in store.values():
        if i["node"] == "police" and i["table"] == "fir_vehicle":
            p = plate_text.normalise(i["data"].get("vehicle_no") or "")
            if p and any(c.isdigit() for c in p):
                fir_plates[i["data"].get("fir_no")].add(p)
    for i in store.values():
        n, t, d = i["node"], i["table"], i["data"]
        if n == "rto" and t == "ownership":
            ties[f"rto.owner:{d.get('owner_id')}"].add(plate_text.normalise(d.get("registration_mark")) or "")
        elif n == "insurance" and t == "policy_holding":
            pol = policies.get(d.get("policy_ref"))
            if pol:
                ties[f"insurance.policyholder:{d.get('holder_ref')}"].add(
                    plate_text.normalise(pol.get("insured_vehicle_no") or "") or "")
        elif n == "police" and t == "fir_party":
            ties[f"police.person:{d.get('person_id')}"] |= fir_plates.get(d.get("fir_no"), set())
    return ties


# ======================================================================
# Comparison and the rules
# ======================================================================
def compare(a: Dict, b: Dict, ref: date) -> Dict:
    g = {"name": _name_sim(a["name"], b["name"])}
    g["phone"] = (a["phone"] == b["phone"]) if a.get("phone") and b.get("phone") else None
    ages = []
    for r in (a, b):
        if r.get("dob"):
            y = _years_between(r["dob"], ref)
            ages.append(y)
        elif r.get("age") is not None:
            ages.append(float(r["age"]) + 0.5)
        else:
            ages.append(None)
    g["age_gap"] = abs(ages[0] - ages[1]) if None not in ages else None
    if a.get("dob") and b.get("dob"):
        g["dob"] = str(a["dob"])[:10] == str(b["dob"])[:10]
    elif g["age_gap"] is not None:
        g["dob"] = g["age_gap"] <= 1.5
    else:
        g["dob"] = None
    g["address"] = rdr.address_similarity(a.get("addr", {}), b.get("addr", {})) if a.get("addr") and b.get("addr") else None
    g["email"] = (a["email"] == b["email"]) if a.get("email") and b.get("email") else None
    g["relative"] = (_name_sim(a["relative"], b["relative"]) >= 0.85) if a.get("relative") and b.get("relative") else None
    return g


def fs_weight(g: Dict) -> Tuple[float, Dict]:
    parts = {}
    for attr, p in FS_PARAMS.items():
        if attr == "name":
            agree = g["name"] >= 0.88
        elif attr == "address":
            agree = None if g["address"] is None else g["address"] >= 0.7
        else:
            agree = g.get(attr)
        if agree is None:
            continue
        m, u = p["m"], p["u"]
        parts[attr] = round(math.log2(m / u) if agree else math.log2((1 - m) / (1 - u)), 3)
    return round(sum(parts.values()), 3), parts


def decide(a: Dict, b: Dict, g: Dict, shared_vehicle: bool) -> Tuple[str, str, Dict]:
    """Priority-ordered rules; the first that applies decides."""
    if g["phone"] and g["name"] >= 0.80:
        return "match", "P1", {}
    if g["age_gap"] is not None and g["age_gap"] > 2.0 and g["name"] < 0.97:
        return "non-match", "P2", {}
    if shared_vehicle and g["name"] >= 0.75:
        return "match", "P3", {}
    if g["name"] < 0.60 and not g["phone"] and not shared_vehicle and not (g["address"] and g["address"] >= 0.7):
        return "non-match", "P4", {}
    w, parts = fs_weight(g)
    if w >= T_UPPER:
        return "match", "FS", {"W": w, "parts": parts}
    if w <= T_LOWER:
        return "non-match", "FS", {"W": w, "parts": parts}
    return "possible", "FS", {"W": w, "parts": parts}


def resolve_people(store: Dict, ref: date) -> Dict:
    recs = person_records(store, ref)
    ties = vehicles_of_person(store)
    # ---- blocking ----
    blocks = defaultdict(set)
    for i, r in enumerate(recs):
        if r["phone"]:
            blocks[f"phone:{r['phone']}"].add(i)
        toks = [t for t in re.split(r"[\s\.]+", r["name"].lower()) if len(t) >= 2]
        if toks:
            blocks[f"surname:{toks[-1][:4]}"].add(i)
            blocks[f"first:{toks[0][:3]}"].add(i)
        for p in ties.get(r["key"], ()):
            if p:
                blocks[f"vehicle:{p}"].add(i)
    pairs = set()
    for members in blocks.values():
        ms = sorted(members)
        for x in range(len(ms)):
            for y in range(x + 1, len(ms)):
                if recs[ms[x]]["key"] != recs[ms[y]]["key"]:
                    pairs.add((ms[x], ms[y]))
    total_pairs = len(recs) * (len(recs) - 1) // 2
    # ---- decisions ----
    decisions = []
    parent = list(range(len(recs)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, j in sorted(pairs):
        a, b = recs[i], recs[j]
        if a["node"] == b["node"] and a["table"] == b["table"]:
            continue                       # one agency's two records are two people unless proven otherwise
        g = compare(a, b, ref)
        shared = bool(ties.get(a["key"], set()) & ties.get(b["key"], set()) - {""})
        verdict, rule, extra = decide(a, b, g, shared)
        decisions.append({"a": a["key"], "b": b["key"], "a_name": a["name"], "b_name": b["name"], "verdict": verdict,
                          "rule": rule, "name_sim": g["name"], "phone": g["phone"], "dob": g["dob"],
                          "address": g["address"], "shared_vehicle": shared, **extra})
        if verdict == "match":
            parent[find(i)] = find(j)
    clusters = defaultdict(list)
    for i in range(len(recs)):
        clusters[find(i)].append(recs[i])
    people = []
    for members in clusters.values():
        people.append(golden_person(members, ties))
    people.sort(key=lambda p: -p["score"])
    for n, p in enumerate(people, 1):
        p["id"] = f"person-{n}"
    return {"people": people, "decisions": decisions,
            "blocking": {"records": len(recs), "all_pairs": total_pairs, "candidate_pairs": len(pairs),
                         "blocks": len(blocks)}}


def golden_person(members: List[Dict], ties) -> Dict:
    """Survivorship: the RTO's name and date of birth, the commonest phone, the RTO's address."""
    order = {"rto": 0, "insurance": 1, "police": 2}
    members = sorted(members, key=lambda r: (order.get(r["node"], 9), -r["score"]))
    name = members[0]["name"]
    phones = defaultdict(int)
    for r in members:
        if r["phone"]:
            phones[r["phone"]] += 1
    dob = next((r["dob"] for r in members if r.get("dob") and r["node"] == "rto"), None) or \
        next((r["dob"] for r in members if r.get("dob")), None)
    addr = next((r for r in members if r.get("addr")), None)
    plates = set()
    for r in members:
        plates |= ties.get(r["key"], set())
    return {"name": name, "aliases": sorted({r["name"] for r in members} - {name}),
            "phones": sorted(phones, key=lambda k: -phones[k]), "dob": dob,
            "address": addr["address"] if addr else None,
            "address_std": rdr.elementise_address(addr["address"])["canonical"] if addr else None,
            "records": [{"key": r["key"], "node": r["node"], "name": r["name"], "id": r["id"]} for r in members],
            "agencies": sorted({r["node"] for r in members}, key=lambda n: order.get(n, 9)),
            "vehicles": sorted(p for p in plates if p), "score": round(max(r["score"] for r in members), 3)}


# ======================================================================
# Vehicles
# ======================================================================
VEHICLE_SOURCES = {
    ("rto", "vehicle_register"): "registration_mark",
    ("insurance", "motor_policy"): "insured_vehicle_no",
    ("police", "theft_and_scrap_register"): "plate_marking",
    ("police", "fir_vehicle"): "vehicle_no",
    ("police", "challan"): "vehicle_no",
    ("camera", "anpr_read"): "observed_mark",
    ("mot", "inspection"): "subject_vehicle",
    ("mot", "compliance_report"): "subject_mark",
}


def resolve_vehicles(store: Dict) -> Dict:
    """Group every vehicle mention by plate; link typo'd marks by chassis or one edit plus agreeing description."""
    mentions = []
    for item in store.values():
        col = VEHICLE_SOURCES.get((item["node"], item["table"]))
        if not col:
            continue
        raw = item["data"].get(col)
        mark = plate_text.normalise(raw or "")
        if not mark or not any(c.isdigit() for c in mark) or sum(c.isalpha() for c in mark) < 2:
            continue
        d = item["data"]
        desc = None
        if item["table"] == "vehicle_register":
            desc = f"{d.get('body_colour') or ''} {d.get('maker') or ''} {d.get('model_name') or ''}"
        elif item["table"] == "motor_policy":
            desc = d.get("vehicle_desc")
        elif item["table"] == "theft_and_scrap_register":
            desc = f"{d.get('vehicle_colour') or ''} {d.get('vehicle_desc') or ''}"
        elif item["table"] == "fir_vehicle":
            desc = d.get("vehicle_desc")
        elif item["table"] == "anpr_read":
            desc = f"{d.get('seen_colour') or ''} {d.get('seen_make') or ''} {d.get('seen_model') or ''}"
        chassis = d.get("frame_serial") or d.get("chassis_no")
        mentions.append({"mark": mark, "raw": raw, "node": item["node"], "table": item["table"], "pk": item["pk"],
                         "desc": desc, "std": rdr.standardise_vehicle(desc) if desc else {},
                         "chassis": chassis, "score": item["score"]})
    by_mark = defaultdict(list)
    for m in mentions:
        by_mark[m["mark"]].append(m)
    # chassis links (V2) and one-edit links with agreeing description (V3)
    canon = {mk: mk for mk in by_mark}
    registered = {m["mark"] for m in mentions if m["table"] == "vehicle_register"}
    chassis_of = {}
    for m in mentions:
        if m["chassis"] and m["table"] == "vehicle_register":
            chassis_of[m["chassis"]] = m["mark"]
    links = []
    for mk, ms in by_mark.items():
        if mk in registered:
            continue
        for m in ms:
            target = chassis_of.get(m["chassis"]) if m["chassis"] else None
            if target and target != mk:
                canon[mk] = target
                links.append({"from": mk, "to": target, "rule": "V2", "why": "same chassis number"})
                break
        if canon[mk] != mk:
            continue
        for reg in registered:
            if _edit1(mk, reg):
                a = next((x["std"] for x in ms if x["std"].get("model")), {})
                b = next((x["std"] for x in by_mark[reg] if x["std"].get("model")), {})
                if a.get("model") and a.get("model") == b.get("model"):
                    canon[mk] = reg
                    links.append({"from": mk, "to": reg, "rule": "V3", "why": "one edit apart and the same model"})
                    break
    vehicles = defaultdict(lambda: {"mentions": [], "score": 0.0})
    for mk, ms in by_mark.items():
        v = vehicles[canon[mk]]
        v["mentions"] += ms
        v["score"] = max(v["score"], max(m["score"] for m in ms))
    out = []
    for mk, v in vehicles.items():
        out.append(golden_vehicle(mk, v["mentions"], v["score"]))
    out.sort(key=lambda v: -v["score"])
    return {"vehicles": out, "links": links}


def _edit1(a: str, b: str) -> bool:
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]]
                                  and a[diff[1]] == b[diff[0]])
    s, l = (a, b) if len(a) < len(b) else (b, a)
    return any(l[:i] + l[i + 1:] == s for i in range(len(l)))


def golden_vehicle(mark: str, mentions: List[Dict], score: float) -> Dict:
    reg = next((m for m in mentions if m["table"] == "vehicle_register"), None)
    std = reg["std"] if reg else {}
    observed = [m["std"] for m in mentions if m["table"] == "anpr_read" and m["std"]]
    conflicts = []
    if reg and observed:
        models = [o.get("model") for o in observed if o.get("model")]
        if models and std.get("model") and sum(1 for x in models if x != std["model"]) >= max(1, len(models) // 2 + 1):
            conflicts.append(f"cameras saw {', '.join(sorted(set(models)))}; the RTO registered a {std['model']}")
        colours = [o.get("colour") for o in observed if o.get("colour") and o.get("colour") != "UNKNOWN"]
        if colours and std.get("colour") and sum(1 for c in colours if c != std["colour"]) >= max(2, len(colours) // 2 + 1):
            conflicts.append(f"cameras saw {', '.join(sorted(set(colours)))}; the RTO has {std['colour']} (repainted?)")
    variants = sorted({m["raw"].strip() for m in mentions if m["raw"] and plate_text.normalise(m["raw"]) != mark})
    return {"plate": mark, "registered": bool(reg), "make": std.get("make"), "model": std.get("model"),
            "colour": std.get("colour"), "written_as": variants[:8],
            "agencies": sorted({m["node"] for m in mentions}), "mentions": len(mentions),
            "conflicts": conflicts, "score": round(score, 3)}
