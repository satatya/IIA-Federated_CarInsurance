"""
Phase 3 evaluation: every number on the Phase 3 Results page and in the report.

    python -m phase3.evaluate              (mediator folder; about two minutes)

It starts its own node processes on this laptop (separate ports, so a running
mediator is not disturbed), federates real sub-queries through them, and
scores the answers against gt_phase3.json -- the truth the generator kept.

    1. schema        tables and FK-PK edges per database, declared and discovered
    2. context       precision and recall of the accumulated context for 60 seed
                     vehicles, against the rows truly about each vehicle (tier 1)
                     and one step beyond it (tier 2); with relevance control off,
                     and with one round only, for comparison; rows shipped
    3. selection     questions without a key: right vehicles? rows shipped with
                     and without the semi-join
    4. documents     P@5, MRR, nDCG@10 and recall for words only (BM25), keys
                     only, the nodes' own ranking, and after verification here
    5. entities      person matching across agencies: blocking, rules, Fellegi-
                     Sunter fitted on half the people and tested on the other half
    6. rules         question parsing (slot accuracy), address elementisation per
                     agency, FIR references read from insurers' free text
    7. scale         a police database with a million challans: what /context
                     touches and ships, against shipping the table
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Dict, List, Set, Tuple

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "node_template"))

from matching import plate_text                       # noqa: E402
import context_engine                                 # noqa: E402
import doc_index                                      # noqa: E402

from phase3 import documents, entity, integrate, lexicon as L, nlq, people as P, rdr   # noqa: E402
from phase3.expand import reference_date               # noqa: E402
from phase3.federation import Federator, LocalNodes, Phase3Nodes   # noqa: E402
from phase3.schema import KEYMAP                       # noqa: E402

OUT = os.path.join(HERE, "phase3", "evaluation.json")
FS_FILE = os.path.join(HERE, "phase3", "fs_params.json")
LOOKUP = {("rto", "rto_office"), ("rto", "financer"), ("insurance", "agent"), ("insurance", "surveyor"),
          ("police", "police_station"), ("police", "traffic_offence"), ("camera", "gantry"),
          ("camera", "camera_unit"), ("mot", "test_centre")}


def pct(x):
    return None if x is None else round(100 * x, 1)


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def plate_of(raw):
    p = plate_text.normalise(raw or "")
    return p if p and any(c.isdigit() for c in p) else None


# ======================================================================
# Ground truth: which rows (node, table, pk) are about which vehicle
# ======================================================================
class Truth:
    def __init__(self, here=HERE):
        with open(os.path.join(here, "gt_phase3.json")) as fh:
            self.g3 = json.load(fh)
        with open(os.path.join(here, "ground_truth.json")) as fh:
            self.gt = json.load(fh)
        self.rows_of: Dict[str, Set] = defaultdict(set)      # plate -> {(node, table, pk)}
        self.plates_of: Dict[Tuple, Set] = defaultdict(set)  # (node, table, pk) -> plates
        self.con = {n: sqlite3.connect(f"file:{os.path.join(here, n + '.db')}?mode=ro", uri=True)
                    for n in ("rto", "insurance", "police", "camera", "mot")}
        for c in self.con.values():
            c.row_factory = sqlite3.Row
        self._build()

    def q(self, node, sql):
        return [dict(r) for r in self.con[node].execute(sql)]

    def tie(self, key, plates):
        for p in plates:
            if p:
                self.rows_of[p].add(key)
                self.plates_of[key].add(p)

    def _build(self):
        g3, gt = self.g3, self.gt
        ins_typo = {ref: a["true_plate"] for ref, anoms in gt["insurance"].items() for a in anoms if a.get("anomaly") == "typo"}
        pol_typo = {k: a["true_plate"] for k, anoms in gt["police"].items() for a in anoms if a.get("anomaly") == "typo"}
        # ---- rto ----
        own_plates = defaultdict(set)
        for r in self.q("rto", "SELECT registration_mark FROM vehicle_register"):
            p = plate_of(r["registration_mark"])
            self.tie(("rto", "vehicle_register", r["registration_mark"]), [p])
            self.tie(("rto", "registration_detail", r["registration_mark"]), [p])
        for r in self.q("rto", "SELECT ownership_id, registration_mark, owner_id FROM ownership"):
            p = plate_of(r["registration_mark"])
            self.tie(("rto", "ownership", str(r["ownership_id"])), [p])
            own_plates[r["owner_id"]].add(p)
        for oid, ps in own_plates.items():
            self.tie(("rto", "owner", oid), ps)
        for r in self.q("rto", "SELECT hypothecation_id, registration_mark FROM hypothecation"):
            self.tie(("rto", "hypothecation", str(r["hypothecation_id"])), [plate_of(r["registration_mark"])])
        # ---- insurance ----
        pol_plate = {}
        for r in self.q("insurance", "SELECT policy_ref, insured_vehicle_no FROM motor_policy"):
            p = ins_typo.get(r["policy_ref"]) or plate_of(r["insured_vehicle_no"])
            pol_plate[r["policy_ref"]] = p
            self.tie(("insurance", "motor_policy", r["policy_ref"]), [p])
        holder_plates = defaultdict(set)
        for r in self.q("insurance", "SELECT policy_ref, holder_ref FROM policy_holding"):
            self.tie(("insurance", "policy_holding", r["policy_ref"]), [pol_plate.get(r["policy_ref"])])
            holder_plates[r["holder_ref"]].add(pol_plate.get(r["policy_ref"]))
        for h, ps in holder_plates.items():
            self.tie(("insurance", "policyholder", h), ps)
        for r in self.q("insurance", "SELECT receipt_no, policy_ref FROM premium_receipt"):
            self.tie(("insurance", "premium_receipt", r["receipt_no"]), [pol_plate.get(r["policy_ref"])])
        for r in self.q("insurance", "SELECT claim_no FROM claim"):
            self.tie(("insurance", "claim", r["claim_no"]), [g3["claims"][r["claim_no"]]["plate"]])
        # ---- police ----
        for r in self.q("police", "SELECT plate_marking FROM theft_and_scrap_register"):
            self.tie(("police", "theft_and_scrap_register", r["plate_marking"]),
                     [pol_typo.get(r["plate_marking"]) or plate_of(r["plate_marking"])])
        fir_plates = {f: set(info["vehicles"]) for f, info in g3["firs"].items()}
        for f, ps in fir_plates.items():
            self.tie(("police", "fir", f), ps)
        for r in self.q("police", "SELECT fir_no, vehicle_no FROM fir_vehicle"):
            self.tie(("police", "fir_vehicle", f"{r['fir_no']}|{r['vehicle_no']}"), fir_plates.get(r["fir_no"], ()))
        person_plates = defaultdict(set)
        for r in self.q("police", "SELECT fir_no, person_id, party_role FROM fir_party"):
            ps = fir_plates.get(r["fir_no"], set())
            self.tie(("police", "fir_party", f"{r['fir_no']}|{r['person_id']}|{r['party_role']}"), ps)
            person_plates[r["person_id"]] |= ps
        for pid, ps in person_plates.items():
            self.tie(("police", "person", pid), ps)
        for r in self.q("police", "SELECT challan_no, vehicle_no FROM challan"):
            t = g3["challans"].get(r["challan_no"], {})
            self.tie(("police", "challan", r["challan_no"]), [t.get("true_plate"), plate_of(r["vehicle_no"])])
        # ---- camera ----
        read_plate = {}
        for r in self.q("camera", "SELECT read_id, observed_mark FROM anpr_read"):
            t = gt["reads"].get(str(r["read_id"]), {})
            ps = {t.get("true_plate") if t.get("kind") == "genuine" else None, plate_of(r["observed_mark"])}
            read_plate[r["read_id"]] = ps
            self.tie(("camera", "anpr_read", str(r["read_id"])), ps)
            self.tie(("camera", "read_capture", str(r["read_id"])), ps)
        for r in self.q("camera", "SELECT alert_id, read_id FROM read_alert"):
            self.tie(("camera", "read_alert", r["alert_id"]), read_plate.get(r["read_id"], ()))
        # ---- mot ----
        insp_plate = {}
        for r in self.q("mot", "SELECT inspection_no, subject_vehicle FROM inspection"):
            insp_plate[r["inspection_no"]] = plate_of(r["subject_vehicle"])
            self.tie(("mot", "inspection", r["inspection_no"]), [insp_plate[r["inspection_no"]]])
        for r in self.q("mot", "SELECT certificate_no, inspection_no FROM certificate"):
            self.tie(("mot", "certificate", r["certificate_no"]), [insp_plate.get(r["inspection_no"])])
        for r in self.q("mot", "SELECT defect_id, inspection_no FROM inspection_defect"):
            self.tie(("mot", "inspection_defect", str(r["defect_id"])), [insp_plate.get(r["inspection_no"])])
        for r in self.q("mot", "SELECT report_ref, subject_mark FROM compliance_report"):
            self.tie(("mot", "compliance_report", r["report_ref"]), [plate_of(r["subject_mark"])])

    def tiers(self, plate: str):
        """Tier 1: rows about the vehicle and its own events. Tier 2: one step beyond --
        the other vehicles in its FIRs and the other vehicles of its owners."""
        t1 = set(self.rows_of.get(plate, ()))
        v = self.g3["vehicles"].get(plate, {})
        beyond = set()
        for f in v.get("firs", []):
            beyond |= set(self.g3["firs"].get(f, {}).get("vehicles", []))
        for pid in v.get("owners", []):
            for oid in self.g3["persons"].get(pid, {}).get("records", {}).get("rto.owner", []):
                beyond |= self.plates_of.get(("rto", "owner", oid), set())
        beyond.discard(plate)
        t2 = set()
        for b in beyond:
            t2 |= self.rows_of.get(b, set())
        t2 -= t1
        return {k for k in t1 if (k[0], k[1]) not in LOOKUP}, {k for k in t2 if (k[0], k[1]) not in LOOKUP}

    def doc_relevance(self, plate: str) -> Dict[str, int]:
        v = self.g3["vehicles"].get(plate, {})
        firs, claims, chs = set(v.get("firs", [])), set(v.get("claims", [])), set(v.get("challans", []))
        owners = set(v.get("owners", []))
        rel = {}
        for doc_id, d in self.g3.get("docs", {}).items():
            a = d.get("about", {})
            if plate in a.get("plates", []):
                rel[doc_id] = 2
            elif firs & set(a.get("firs", [])) or claims & set(a.get("claims", [])) or chs & set(a.get("challans", [])):
                rel[doc_id] = 2
            elif owners & set(a.get("persons", [])):
                rel[doc_id] = 1
        return rel


# ======================================================================
def start_nodes(base: int = 29100):
    os.environ["P3_PORT_BASE"] = str(base)
    import phase3.federation as fed
    fed.PORT_BASE = base
    for k in ("RTO_NODE_URL", "INSURANCE_NODE_URL", "POLICE_NODE_URL"):
        os.environ.pop(k, None)
    local = LocalNodes(HERE)
    nodes = Phase3Nodes(local)
    for n in fed.NODES:
        if not local.ensure(n):
            raise SystemExit(f"could not start the {n} node: {local.errors.get(n)}")
    return local, nodes


def pick_seeds(truth: Truth, n_each=15, seed=7):
    rng = random.Random(seed)
    g3 = truth.g3
    rto = {plate_of(r["registration_mark"]) for r in truth.q("rto", "SELECT registration_mark FROM vehicle_register WHERE holder_name IS NOT NULL")}
    stolen = sorted({info["vehicles"][0] for info in g3["firs"].values() if info["kind"] == "theft"} & rto)
    accident = sorted({p for info in g3["firs"].values() if info["kind"] == "accident" for p in info["vehicles"]} & rto)
    challaned = sorted(p for p, v in g3["vehicles"].items() if len(v.get("challans", [])) >= 2 and p in rto)
    plain = sorted(rto - set(stolen) - set(accident) - set(challaned))
    out = []
    for group in (stolen, accident, challaned, plain):
        cands = [p for p in group if p not in out]
        out += rng.sample(cands, min(n_each, len(cands)))
    return out


# ======================================================================
# 2. context
# ======================================================================
def eval_context(fed: Federator, truth: Truth, seeds: List[str]):
    variants = {
        "pushdown with relevance control (ours)": ({}, None),
        "one round only (no 'beyond')": ({}, 1),
        "no relevance control (decay 1, no threshold, no fan-out cap)": (
            {"decay": 1.0, "min_score": 0.0, "fanout_cap": 100000, "limit": 5000, "hops": 2}, None),
    }
    out = {}
    answers = {}
    for name, (over, rounds) in variants.items():
        fed.req_overrides = over
        rows = []
        for p in seeds:
            seed = {"keys": {"plate": [p]}, "filters": {}, "intents": [], "status": {}, "window": None,
                    "relations": []}
            t0 = time.perf_counter()
            res = fed.run(seed, max_rounds=rounds)
            ms = (time.perf_counter() - t0) * 1000
            got = {(r["node"], r["table"], r["pk"]) for r in res["store"].values()
                   if (r["node"], r["table"]) not in LOOKUP}
            t1, t2 = truth.tiers(p)
            rel = t1 | t2
            prec = len(got & rel) / len(got) if got else None
            rows.append({"plate": p, "precision": prec, "recall1": len(got & t1) / len(t1) if t1 else None,
                         "recall2": len(got & t2) / len(t2) if t2 else None, "returned": len(got),
                         "shipped": res["stats"]["rows_shipped"], "held": res["stats"]["rows_held_by_nodes"]["total"],
                         "calls": res["stats"]["calls"], "rounds": len(res["rounds"]), "ms": ms})
            if name.endswith("(ours)"):
                answers[p] = res
        out[name] = {"precision": mean([r["precision"] for r in rows]), "recall_tier1": mean([r["recall1"] for r in rows]),
                     "recall_tier2": mean([r["recall2"] for r in rows]), "rows_returned": mean([r["returned"] for r in rows]),
                     "rows_shipped": mean([r["shipped"] for r in rows]), "rows_held": mean([r["held"] for r in rows]),
                     "calls": mean([r["calls"] for r in rows]), "rounds": mean([r["rounds"] for r in rows]),
                     "ms": mean([r["ms"] for r in rows]), "queries": len(rows)}
    fed.req_overrides = {}
    return out, answers


# ======================================================================
# 3. selection
# ======================================================================
def eval_selection(fed: Federator, truth: Truth):
    g3, gt = truth.g3, truth.gt
    cases = []
    stolen = {info["vehicles"][0] for info in g3["firs"].values() if info["kind"] == "theft"}
    by_model = Counter(gt["vehicles"][p]["model"] for p in stolen if p in gt["vehicles"])
    model = by_model.most_common(1)[0][0]
    rto_model = {plate_of(r["registration_mark"]) for r in truth.q(
        "rto", f"SELECT registration_mark FROM vehicle_register WHERE model_name LIKE '%{model.upper()}%'")}
    cases.append((f"Stolen {model} cars", stolen & rto_model))
    pend = {g3["challans"][r["challan_no"]]["true_plate"] or plate_of(r["vehicle_no"])
            for r in truth.q("police", "SELECT challan_no, vehicle_no FROM challan WHERE challan_status IN ('Pending','Sent to virtual court')")}
    pend_written = {plate_of(r["vehicle_no"]) for r in truth.q(
        "police", "SELECT vehicle_no FROM challan WHERE challan_status IN ('Pending','Sent to virtual court')")}
    cases.append(("Pending challans of stolen vehicles", stolen & (pend | pend_written)))
    scrapped = {plate_of(r["plate_marking"]) for r in truth.q("police", "SELECT plate_marking FROM theft_and_scrap_register WHERE shredded = 1")}
    cases.append(("Scrapped vehicles", scrapped))
    out = []
    for q, expected in cases:
        seed = nlq.parse(q, fed.ref)
        res = fed.run(seed, max_rounds=1)
        sel = res["selection"] or {"steps": [], "matched": 0}
        got = set(res["seed_keys"].get("plate", []))
        matched_all = set()
        steps = sel["steps"]
        shipped = sum((s.get("rows_shipped") or 0) for s in steps)
        naive = sum((s.get("matched") or 0) for s in steps if s["step"] == "estimate")
        exp = {p for p in expected if p}
        # the federator keeps at most MAX_SEED_VEHICLES; score what it kept against the truth
        found = sel.get("matched", 0)
        out.append({"question": q, "expected": len(exp), "found": found,
                    "precision": len(got & exp) / len(got) if got else None,
                    "recall": None if not exp else min(1.0, len(got & exp) / min(len(exp), fed.MAX_SEED_VEHICLES)),
                    "rows_shipped_semi_join": shipped, "rows_if_each_condition_shipped": naive,
                    "steps": [f"{s['step']} {s['node']}: {s['label']} -> {s.get('matched')}" for s in steps]})
    return out


# ======================================================================
# 4. documents
# ======================================================================
def ranking_metrics(ranked: List[str], rel: Dict[str, int], k=10):
    if not rel:
        return None
    p5 = sum(1 for d in ranked[:5] if d in rel) / 5
    p10 = sum(1 for d in ranked[:10] if d in rel) / 10
    rr = next((1 / (i + 1) for i, d in enumerate(ranked) if d in rel), 0.0)
    dcg = sum((2 ** rel.get(d, 0) - 1) / math.log2(i + 2) for i, d in enumerate(ranked[:k]))
    ideal = sorted(rel.values(), reverse=True)[:k]
    idcg = sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(ideal))
    r20 = sum(1 for d in ranked[:20] if d in rel) / len(rel)
    return {"p5": p5, "p10": p10, "mrr": rr, "ndcg10": dcg / idcg if idcg else 0.0, "r20": r20}


def eval_documents(fed: Federator, truth: Truth, answers: Dict):
    nodes = fed.nodes
    acc = defaultdict(list)
    keyless = 0
    for plate, res in answers.items():
        rel = truth.doc_relevance(plate)
        if not rel:
            continue
        ans = integrate.assemble(res["store"], fed.ref)
        seed = {"intents": [], "filters": {}, "status": {}}
        query = documents.build_query(ans, res["store"], seed)
        # a) words only: BM25 over the context's words, no keys
        # b) keys only
        # c) the nodes' own ranking (keys + words), merged by normalised score
        variants = {"words only (BM25)": dict(query, keys={}), "keys only (exact and approximate)": dict(query, terms=[]),
                    "the nodes' ranking (keys + words)": query}
        for name, q in variants.items():
            q = dict(q, k=20)
            merged = []
            for n in documents.DOC_NODES:
                try:
                    r = nodes.call(n, "POST", "/search", q)
                except Exception:                                   # noqa: BLE001
                    continue
                hits = r.get("results", [])
                top = max([h["score"] for h in hits] or [1.0]) or 1.0
                merged += [(h["score"] / top + 0.001 * h["score"], h["doc_id"]) for h in hits]
            merged.sort(key=lambda x: -x[0])
            m = ranking_metrics([d for _, d in merged], rel)
            if m:
                acc[name].append(m)
        # d) verified and reranked at the mediator (the full pipeline)
        full = documents.run(nodes, fed.pool, ans, res["store"], seed)
        ranked = [d["doc_id"] for d in full["integrated"]] + [d["doc_id"] for d in full["unverified"]]
        m = ranking_metrics(ranked, rel)
        if m:
            acc["verified at the mediator (ours)"].append(m)
        integ = [d["doc_id"] for d in full["integrated"]]
        if integ:
            acc["_integrated_precision"].append(sum(1 for d in integ if d in rel) / len(integ))
        keyless += sum(1 for d in full["integrated"] if any(e.startswith("no plate") for e in d["evidence"]))
    out = {}
    for name, ms in acc.items():
        if name.startswith("_"):
            continue
        out[name] = {k: mean([m[k] for m in ms]) for k in ("p5", "p10", "mrr", "ndcg10", "r20")}
        out[name]["queries"] = len(ms)
    out["_integrated_precision"] = mean(acc["_integrated_precision"])
    out["_keyless_verified"] = keyless
    return out


# ======================================================================
# 5. entity matching
# ======================================================================
def person_store(truth: Truth):
    """Every person record and the rows that tie it to a vehicle, as a context store."""
    store = {}

    def add(node, table, pk, data):
        store[(node, table, pk)] = {"node": node, "table": table, "pk": pk, "score": 1.0, "data": data}
    for r in truth.q("rto", "SELECT * FROM owner"):
        add("rto", "owner", r["owner_id"], r)
    for r in truth.q("rto", "SELECT * FROM ownership"):
        add("rto", "ownership", str(r["ownership_id"]), r)
    for r in truth.q("insurance", "SELECT * FROM policyholder"):
        add("insurance", "policyholder", r["holder_ref"], r)
    for r in truth.q("insurance", "SELECT * FROM policy_holding"):
        add("insurance", "policy_holding", r["policy_ref"], r)
    for r in truth.q("insurance", "SELECT * FROM motor_policy"):
        add("insurance", "motor_policy", r["policy_ref"], r)
    for r in truth.q("police", "SELECT * FROM person"):
        add("police", "person", r["person_id"], r)
    for r in truth.q("police", "SELECT * FROM fir_party"):
        add("police", "fir_party", f"{r['fir_no']}|{r['person_id']}|{r['party_role']}", r)
    for r in truth.q("police", "SELECT * FROM fir_vehicle"):
        add("police", "fir_vehicle", f"{r['fir_no']}|{r['vehicle_no']}", r)
    return store


def pid_of_record(truth: Truth):
    m = {}
    for pid, rec in truth.g3["persons"].items():
        for kind, ids in rec["records"].items():
            for i in ids:
                m[f"{kind}:{i}"] = pid
    return m


def eval_entities(truth: Truth, ref: date):
    store = person_store(truth)
    pid = pid_of_record(truth)
    recs = entity.person_records(store, ref)
    ties = entity.vehicles_of_person(store)
    # blocking, as resolve_people does it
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
    for ms in blocks.values():
        ms = sorted(ms)
        for x in range(len(ms)):
            for y in range(x + 1, len(ms)):
                a, b = recs[ms[x]], recs[ms[y]]
                if a["node"] != b["node"]:
                    pairs.add((ms[x], ms[y]))
    by_pid = defaultdict(list)
    for i, r in enumerate(recs):
        by_pid[pid.get(r["key"])].append(i)
    true_pairs = set()
    for p, idx in by_pid.items():
        if p is None:
            continue
        for x in range(len(idx)):
            for y in range(x + 1, len(idx)):
                if recs[idx[x]]["node"] != recs[idx[y]]["node"]:
                    true_pairs.add(tuple(sorted((idx[x], idx[y]))))
    n = len(recs)
    cross = sum(1 for x in range(n) for y in range(x + 1, n) if recs[x]["node"] != recs[y]["node"]) if n < 4000 else None
    blocking = {"records": n, "cross_agency_pairs": cross, "candidate_pairs": len(pairs),
                "pair_completeness": len(true_pairs & pairs) / len(true_pairs) if true_pairs else None,
                "reduction_ratio": 1 - len(pairs) / cross if cross else None, "true_pairs": len(true_pairs)}
    # features for every candidate pair
    feats = []
    for i, j in sorted(pairs):
        a, b = recs[i], recs[j]
        g = entity.compare(a, b, ref)
        shared = bool(ties.get(a["key"], set()) & ties.get(b["key"], set()) - {""})
        same = pid.get(a["key"]) is not None and pid.get(a["key"]) == pid.get(b["key"])
        feats.append((i, j, g, shared, same, pid.get(a["key"]), pid.get(b["key"])))
    # fit m and u on the training half of the people (by person id)
    import hashlib

    def train_half(p):
        return p is not None and int(hashlib.md5(p.encode()).hexdigest(), 16) % 2 == 0
    train = [f for f in feats if train_half(f[5]) and train_half(f[6]) or (not f[4] and train_half(f[5]))]
    test = [f for f in feats if f not in train]
    params = {}
    for attr in entity.FS_PARAMS:
        def agree(g):
            if attr == "name":
                return g["name"] >= 0.88
            if attr == "address":
                return None if g["address"] is None else g["address"] >= 0.7
            return g.get(attr)
        m_obs = [agree(f[2]) for f in train if f[4] and agree(f[2]) is not None]
        u_obs = [agree(f[2]) for f in train if not f[4] and agree(f[2]) is not None]
        m = (sum(m_obs) + 1) / (len(m_obs) + 2)
        u = (sum(u_obs) + 1) / (len(u_obs) + 2)
        params[attr] = {"m": round(min(0.99, m), 4), "u": round(max(0.0005, u), 4)}
    saved = dict(entity.FS_PARAMS)
    entity.FS_PARAMS.update(params)
    # thresholds: choose T_U on the training half for the best F1 of FS alone; T_L = T_U - 6
    best = (0, 6.0)
    for tu in [x / 2 for x in range(0, 30)]:
        tp = fp = fn = 0
        for f in train:
            w, _ = entity.fs_weight(f[2])
            hit = w >= tu
            tp += hit and f[4]
            fp += hit and not f[4]
            fn += (not hit) and f[4]
        f1 = 2 * tp / (2 * tp + fp + fn) if tp else 0
        best = max(best, (f1, tu))
    entity.T_UPPER, entity.T_LOWER = best[1], best[1] - 6.0
    with open(FS_FILE, "w") as fh:
        json.dump({"params": params, "t_upper": entity.T_UPPER, "t_lower": entity.T_LOWER,
                   "fitted_on_pairs": len(train), "note": "m, u fitted on the training half of the people"}, fh, indent=1)

    def score(decide_fn, data):
        tp = fp = fn = 0
        for f in data:
            hit = decide_fn(f)
            tp += hit and f[4]
            fp += hit and not f[4]
            fn += (not hit) and f[4]
        p = tp / (tp + fp) if tp + fp else None
        r = tp / (tp + fn) if tp + fn else None
        return {"precision": p, "recall": r, "f1": (2 * p * r / (p + r)) if p and r else None, "tp": tp, "fp": fp, "fn": fn}

    def rules_only(f):
        g, shared = f[2], f[3]
        if g["phone"] and g["name"] >= 0.80:
            return True
        if g["age_gap"] is not None and g["age_gap"] > 2.0 and g["name"] < 0.97:
            return False
        return bool(shared and g["name"] >= 0.75)

    def fs_only(f):
        return entity.fs_weight(f[2])[0] >= entity.T_UPPER

    def final(f):
        a, b = recs[f[0]], recs[f[1]]
        return entity.decide(a, b, f[2], f[3])[0] == "match"

    def name_only(f):
        return f[2]["name"] >= 0.9
    rule_ids = Counter(entity.decide(recs[f[0]], recs[f[1]], f[2], f[3])[1] for f in test)
    possible = sum(1 for f in test if entity.decide(recs[f[0]], recs[f[1]], f[2], f[3])[0] == "possible")
    out = {"blocking": blocking, "fitted": params, "t_upper": entity.T_UPPER, "test_pairs": len(test),
           "variants": {"name similarity alone (>= 0.9)": score(name_only, test),
                        "rules P1-P4 only": score(rules_only, test),
                        "Fellegi-Sunter alone": score(fs_only, test),
                        "rules, then Fellegi-Sunter (ours)": score(final, test)},
           "decided_by": dict(rule_ids), "left_for_review": possible}
    out["final"] = out["variants"]["rules, then Fellegi-Sunter (ours)"]
    return out


# ======================================================================
# 6. rules: questions, addresses, FIR references
# ======================================================================
def question_set(truth: Truth, ref: date, n=8, seed=11):
    rng = random.Random(seed)
    g3, gt = truth.g3, truth.gt
    rto = [plate_of(r["registration_mark"]) for r in truth.q("rto", "SELECT registration_mark FROM vehicle_register WHERE holder_name IS NOT NULL")]
    cases = []
    for p in rng.sample(rto, n):
        style = rng.choice(["spaced", "hyphenated", "compact", "lower"])
        txt = p.lower() if style == "lower" else (p if style == "compact" else plate_text.format_as(p, style))
        cases.append((rng.choice([f"Everything about {txt}", f"show me {txt}", f"what do we know about vehicle {txt}?"]),
                      {"keys": {"plate": [p]}}))
    owners = rng.sample(sorted(g3["current_owner"].values()), n)
    for pid in owners:
        name = g3["persons_truth"][pid]["name"]
        q, exp = rng.choice([
            (f"pending challans of {name}", {"keys": {"person": [name]}, "intents": ["challan"], "status": {"challan": "pending"}}),
            (f"vehicles owned by {name}", {"keys": {"person": [name]}}),
            (f"Show challans for {name.lower()}", {"keys": {"person": [name]}, "intents": ["challan"]})])
        cases.append((q, exp))
    models = ["Swift", "Brezza", "Creta", "City", "Activa 6G", "Grand i10 Nios", "Nexon", "Innova Crysta"]
    aliases = {"Swift": "Swift", "Brezza": "Brezza", "Creta": "Creta", "City": "Honda City", "Activa 6G": "Activa",
               "Grand i10 Nios": "i10", "Nexon": "Nexon", "Innova Crysta": "Innova"}
    cities = ["Gurugram", "Noida", "Mumbai", "Bengaluru", "Jaipur"]
    for m in rng.sample(models, 6):
        city = rng.choice(cities)
        cases.append((f"stolen {aliases[m]} cars in {city}",
                      {"intents": ["theft"], "filters": {"model": m, "place": city}}))
    gantries = [("NH-48 Gurugram toll", "NH-48 Gurugram toll plaza"), ("DND", "DND Flyway Sector 15"),
                ("Yamuna Expressway", "Yamuna Expressway km 42"), ("WEH Andheri", "Mumbai WEH Andheri")]
    months = ["January", "March", "July", "September", "November"]
    for gname, full in gantries:
        mo = rng.choice(months)
        mi = L.MONTHS[mo.lower()]
        y = 2025
        last = (date(y + (mi == 12), mi % 12 + 1, 1) - timedelta(days=1)).isoformat()
        cases.append((f"accidents near {gname} in {mo} {y}",
                      {"intents": ["accident"], "filters": {"place": full},
                       "window": {"from": f"{y}-{mi:02d}-01", "to": last}}))
    firs = rng.sample(sorted(g3["firs"]), 4)
    for f in firs:
        _, y, n_ = f.split("/")
        cases.append((rng.choice([f"claims for FIR No. {n_}/{y}", f"who was involved in {f}?", f"fir no {n_} dt {y}"]),
                      {"keys": {"fir": [f]}}))
    for ch in rng.sample(sorted(g3["challans"]), 3):
        cases.append((f"challan {ch}", {"keys": {"challan": [ch]}, "intents": ["challan"]}))
    cases += [
        (f"paid challans since March 2026", {"intents": ["challan"], "status": {"challan": "paid"},
                                              "window": {"from": "2026-03-01", "to": ref.isoformat()}}),
        ("white Brezza seen at DND last month", {"intents": ["sighting"], "filters": {"colour": "WHITE", "model": "Brezza",
                                                  "place": "DND Flyway Sector 15"},
                                                  "window": {"from": (ref - timedelta(days=30)).isoformat(), "to": ref.isoformat()}}),
        ("which city had the most accidents", {"intents": ["accident"], "filters": {}}),
        ("vehicles that may be stolen in Noida", {"intents": ["theft"], "filters": {"place": "Noida"}}),
        ("settled claims of stolen bikes", {"intents": ["claim", "theft"], "status": {"claim": "settled"},
                                            "filters": {"body": "Motorcycle"}}),
        ("is it fine if my challan was paid?", {"intents": ["challan"], "status": {"challan": "paid"}}),
    ]
    return cases


def eval_questions(truth: Truth, ref: date):
    cases = question_set(truth, ref)
    slots = defaultdict(lambda: [0, 0])
    full = 0
    fails = []
    for q, exp in cases:
        s = nlq.parse(q, ref)
        ok_all = True
        got = {"keys": s["keys"], "intents": sorted(s["intents"]), "status": s["status"],
               "window": s["window"], "filters": {}}
        f = s["filters"]
        for k in ("model", "colour", "body"):
            if f.get(k):
                got["filters"][k] = f[k]
        if f.get("place"):
            got["filters"]["place"] = f["place"]["value"]
        checks = {}
        for kind, vals in (exp.get("keys") or {}).items():
            checks[f"key:{kind}"] = sorted(got["keys"].get(kind, [])) == sorted(vals)
        if "intents" in exp:
            checks["intents"] = sorted(exp["intents"]) == got["intents"]
        if "status" in exp:
            checks["status"] = exp["status"] == got["status"]
        if "window" in exp:
            checks["window"] = exp["window"] == got["window"]
        for k, v in (exp.get("filters") or {}).items():
            checks[f"filter:{k}"] = got["filters"].get(k) == v
        if "filters" in exp and not exp["filters"]:
            checks["no spurious filter"] = not got["filters"]
        for slot, ok in checks.items():
            base = slot.split(":")[0]
            slots[base][0] += ok
            slots[base][1] += 1
            ok_all &= ok
        full += ok_all
        if not ok_all:
            fails.append({"question": q, "expected": exp, "got": got,
                          "wrong": [k for k, v in checks.items() if not v]})
    return {"questions": len(cases), "fully_correct": full,
            "slots": {k: {"correct": v[0], "of": v[1]} for k, v in slots.items()}, "failures": fails}


def eval_addresses(truth: Truth):
    g3 = truth.g3
    rec_addr = {}
    for r in truth.q("rto", "SELECT owner_id, permanent_address FROM owner"):
        rec_addr[f"rto.owner:{r['owner_id']}"] = ("rto", r["permanent_address"])
    for r in truth.q("insurance", "SELECT holder_ref, correspondence_address FROM policyholder"):
        rec_addr[f"insurance.policyholder:{r['holder_ref']}"] = ("insurance", r["correspondence_address"])
    for r in truth.q("police", "SELECT person_id, residence FROM person"):
        rec_addr[f"police.person:{r['person_id']}"] = ("police", r["residence"])
    pid = pid_of_record(truth)
    acc = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    patterns = defaultdict(Counter)
    for key, (agency, text) in rec_addr.items():
        p = pid.get(key)
        if not p or not text:
            continue
        truth_addr = g3["persons_truth"][p]["addr"]
        e = rdr.elementise_address(text)
        f = e["fields"]
        patterns[agency][e["pattern"]] += 1
        for field, want in (("area", truth_addr["locality"]), ("city", truth_addr["city"]),
                            ("pin", truth_addr["pin"]), ("house", truth_addr["house"])):
            got = f.get(field) or (f.get("pin_inferred") if field == "pin" else None)
            acc[agency][field][0] += (str(got) == str(want))
            acc[agency][field][1] += 1
    return {"accuracy": {a: {k: v[0] / v[1] for k, v in fs.items()} for a, fs in acc.items()},
            "records": {a: next(iter(fs.values()))[1] for a, fs in acc.items()},
            "patterns": {a: c.most_common(5) for a, c in patterns.items()}}


def eval_fir_refs(truth: Truth):
    rows = truth.q("insurance", "SELECT claim_no, police_report_no FROM claim WHERE police_report_no IS NOT NULL")
    ok, by_rule = 0, Counter()
    for r in rows:
        std = rdr.standardise_fir_ref(r["police_report_no"])
        want = truth.g3["claims"][r["claim_no"]]["fir"]
        ok += std.get("fir") == want
        by_rule[std.get("rule")] += 1
    return {"references": len(rows), "correct": ok, "by_rule": dict(by_rule)}


# ======================================================================
# 7. scale
# ======================================================================
def eval_scale(truth: Truth, n=1_000_000):
    tmp = tempfile.mkdtemp(prefix="p3-scale-")
    db = os.path.join(tmp, "police.db")
    shutil.copy2(os.path.join(HERE, "police.db"), db)
    con = sqlite3.connect(db)
    rng = random.Random(5)
    t0 = time.time()
    con.execute("DROP INDEX IF EXISTS p3_ix_ch_plate")
    states = ["DL", "HR", "UP", "MH", "KA"]
    offences = [r[0] for r in con.execute("SELECT offence_code FROM traffic_offence")]
    batch = []
    for i in range(n):
        plate = f"{rng.choice(states)}{rng.randint(1, 99)}{rng.choice('ABCDEFGHJK')}{rng.choice('ABCDEFGHJK')}{rng.randint(1, 9999):04d}"
        batch.append((f"ZZ{i:012d}", plate, rng.choice(offences), "2026-01-01 10:00:00", "synthetic", None, "HHD", 500,
                      rng.choice(["Pending", "Paid"]), None))
        if len(batch) == 50000:
            con.executemany("INSERT INTO challan VALUES (?,?,?,?,?,?,?,?,?,?)", batch)
            batch = []
    if batch:
        con.executemany("INSERT INTO challan VALUES (?,?,?,?,?,?,?,?,?,?)", batch)
    con.execute("CREATE INDEX p3_ix_ch_plate ON challan(UPPER(REPLACE(REPLACE(vehicle_no, ' ', ''), '-', '')))")
    con.execute("ANALYZE")
    con.commit()
    total = con.execute("SELECT COUNT(*) FROM challan").fetchone()[0]
    build_s = time.time() - t0
    con.close()

    def connect():
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        c.row_factory = sqlite3.Row
        return c
    c = connect()
    g = context_engine.SchemaGraph(c)
    c.close()
    eng = context_engine.ContextEngine(connect, g)
    stolen = [info["vehicles"][0] for info in truth.g3["firs"].values() if info["kind"] == "theft"][:5]
    runs = []
    for p in stolen:
        t1 = time.perf_counter()
        res = eng.run({"anchors": [{"type": "plate", "values": [p]}], "keymap": KEYMAP["police"], "hops": 2,
                       "limit": 90, "fanout_cap": 25})
        runs.append({"ms": (time.perf_counter() - t1) * 1000, "returned": res["stats"]["rows_returned"],
                     "examined": res["stats"]["rows_examined"], "summaries": len(res["summaries"])})
    plan = eng.explain("SELECT * FROM challan WHERE UPPER(REPLACE(REPLACE(vehicle_no, ' ', ''), '-', '')) IN (:v)",
                       {"v": stolen[0]})
    c = connect()
    t2 = time.perf_counter()
    sample_bytes, count = 0, 0
    for r in c.execute("SELECT * FROM challan"):          # what a mediator pulling the table would read
        if count < 20000:
            sample_bytes += len(json.dumps(list(r)))
        count += 1
    full_ms = (time.perf_counter() - t2) * 1000
    size = sample_bytes * count / max(1, min(count, 20000))
    c.close()
    shutil.rmtree(tmp, ignore_errors=True)
    return {"challans": total, "build_s": round(build_s, 1), "context_ms": mean([r["ms"] for r in runs]),
            "rows_returned": mean([r["returned"] for r in runs]), "rows_examined": mean([r["examined"] for r in runs]),
            "plan": plan, "naive_read_ms": round(full_ms), "naive_payload_mb": round(size / 1e6, 1)}


# ======================================================================
def main():
    started = time.time()
    ref = reference_date(HERE)
    truth = Truth()
    print("Starting evaluation nodes...")
    local, nodes = start_nodes()
    fed = Federator(nodes, ref)
    try:
        # 1. schema
        schema = {}
        for n in ("rto", "insurance", "police", "camera", "mot"):
            g = nodes.call(n, "GET", "/graph")
            schema[n] = {"tables": len(g["tables"]), "declared": sum(1 for e in g["edges"] if e["kind"] == "declared"),
                         "discovered": [f"{e['from']}.{e['from_col']} -> {e['to']}.{e['to_col']}" for e in g["edges"]
                                        if e["kind"] == "discovered"],
                         "rows": sum(t["rows"] for t in g["tables"].values())}
        print("  schema done")
        seeds = pick_seeds(truth)
        ctx, answers = eval_context(fed, truth, seeds)
        print("  context done")
        sel = eval_selection(fed, truth)
        print("  selection done")
        docs = eval_documents(fed, truth, answers)
        print("  documents done")
    finally:
        local.stop()
    ents = eval_entities(truth, ref)
    print("  entities done")
    qs = eval_questions(truth, ref)
    addr = eval_addresses(truth)
    firs = eval_fir_refs(truth)
    print("  rules done")
    scale = eval_scale(truth)
    print("  scale done")
    out = build_report(ref, schema, ctx, sel, docs, ents, qs, addr, firs, scale, len(seeds))
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1, default=str)
    with open(os.path.join(HERE, "phase3", "EVALUATION.md"), "w", encoding="utf-8") as fh:
        fh.write(to_markdown(out))
    print(f"\nWritten {OUT} and phase3/EVALUATION.md in {time.time() - started:.0f}s")
    for title, t in out["tables"].items():
        print(f"\n{title}")
        print("  " + " | ".join(t["columns"]))
        for r in t["rows"]:
            print("  " + " | ".join(str(x) for x in r))


def build_report(ref, schema, ctx, sel, docs, ents, qs, addr, firs, scale, n_seeds):
    f = lambda x: "—" if x is None else f"{x * 100:.1f}%"         # noqa: E731
    n = lambda x: "—" if x is None else f"{x:,.0f}"               # noqa: E731
    tables = {}
    tables["1. Each database: tables and FK-PK edges"] = {
        "columns": ["Database", "Tables", "Declared FK-PK", "Discovered from the data", "Rows"],
        "rows": [[k, v["tables"], v["declared"], "; ".join(v["discovered"]) or "—", n(v["rows"])] for k, v in schema.items()],
        "note": "Declared edges come from PRAGMA foreign_key_list; discovered ones are inclusion dependencies the node finds in its own data."}
    tables[f"2. Context discovered for {n_seeds} seed vehicles (stolen, in accidents, challaned, ordinary)"] = {
        "columns": ["Variant", "Precision", "Recall: the vehicle and its events", "Recall: one step beyond", "Rows returned",
                    "Rows shipped", "Rows held by the nodes", "Sub-queries", "Time"],
        "rows": [[k, f(v["precision"]), f(v["recall_tier1"]), f(v["recall_tier2"]), n(v["rows_returned"]),
                  n(v["rows_shipped"]), n(v["rows_held"]), n(v["calls"]), f"{v['ms']:.0f} ms"] for k, v in ctx.items()],
        "note": "Relevant = rows truly about the vehicle (its registration, owners, policies, claims, FIRs and their parties, "
                "challans, sightings, inspections) and, one step beyond, rows about the other vehicle in its FIRs and its "
                "owners' other vehicles. Lookup tables are left out of both counts. A naive mediator ships every row held."}
    tables["3. Questions with no key: the selection phase"] = {
        "columns": ["Question", "Vehicles in the truth", "Found", "Precision", "Recall", "Rows shipped (semi-join)",
                    "Rows if every condition shipped its matches"],
        "rows": [[s["question"], s["expected"], s["found"], f(s["precision"]), f(s["recall"]), n(s["rows_shipped_semi_join"]),
                  n(s["rows_if_each_condition_shipped"])] for s in sel],
        "note": "Recall is over at most the 12 vehicles the context follows. The semi-join ships the most selective node's "
                "match set and restricts the next node to those plates."}
    tables["4. Documents found with the context"] = {
        "columns": ["Ranking", "P@5", "P@10", "MRR", "nDCG@10", "Recall@20", "Queries"],
        "rows": [[k, f(v["p5"]), f(v["p10"]), f"{v['mrr']:.3f}", f"{v['ndcg10']:.3f}", f(v["r20"]), v["queries"]]
                 for k, v in docs.items() if not k.startswith("_")],
        "note": f"Relevant documents: about the vehicle, its FIRs, claims or challans (grade 2) or its owners (grade 1). "
                f"Of the documents integrated after verification, {f(docs.get('_integrated_precision'))} are truly relevant; "
                f"{docs.get('_keyless_verified', 0)} were attached with no plate or number at all (same model, place and week)."}
    v = ents["variants"]
    tables["5. People matched across RTO, insurer and police (held-out half)"] = {
        "columns": ["Method", "Precision", "Recall", "F1", "True matches found", "False matches"],
        "rows": [[k, f(x["precision"]), f(x["recall"]), f(x["f1"]), x["tp"], x["fp"]] for k, x in v.items()],
        "note": f"Blocking (same phone, surname block, first-name block or vehicle) kept {ents['blocking']['candidate_pairs']:,} "
                f"of {n(ents['blocking']['cross_agency_pairs'])} cross-agency pairs (reduction {f(ents['blocking']['reduction_ratio'])}) "
                f"and {f(ents['blocking']['pair_completeness'])} of the true pairs. Fellegi-Sunter m and u fitted on the other "
                f"half of the people; decisions by rule: {ents['decided_by']}; {ents['left_for_review']} pairs left for review."}
    tables["6a. Questions read by the RDR rules"] = {
        "columns": ["Slot", "Correct", "Of"],
        "rows": [[k, x["correct"], x["of"]] for k, x in qs["slots"].items()] + [["whole question", qs["fully_correct"], qs["questions"]]],
        "note": "Failures: " + ("; ".join(f"'{x['question']}' ({', '.join(x['wrong'])})" for x in qs["failures"][:8]) or "none")}
    acc = addr["accuracy"]
    tables["6b. Composite addresses elementised by RDR (against the true address)"] = {
        "columns": ["Agency", "Records", "Area", "City", "PIN (read or inferred)", "House number", "Commonest patterns"],
        "rows": [[a, addr["records"][a], f(acc[a]["area"]), f(acc[a]["city"]), f(acc[a]["pin"]), f(acc[a]["house"]),
                  ", ".join(f"{p} ({c})" for p, c in addr["patterns"][a][:3])] for a in acc],
        "note": "Pattern symbols as in the lecture: ^ number, K block, B building, T street, A area, C city, S state, P PIN, L landmark, + unknown."}
    tables["6c. Insurers' police-report references read as FIR numbers"] = {
        "columns": ["References", "Read correctly", "By rule"],
        "rows": [[firs["references"], firs["correct"], ", ".join(f"{k}: {v}" for k, v in firs["by_rule"].items())]]}
    tables["7. A million challans at the police node"] = {
        "columns": ["Challans", "/context time", "Rows examined", "Rows returned", "Query plan", "Reading the table instead", "Payload of shipping it"],
        "rows": [[n(scale["challans"]), f"{scale['context_ms']:.1f} ms", n(scale["rows_examined"]), n(scale["rows_returned"]),
                  "; ".join(scale["plan"]), f"{scale['naive_read_ms']:,} ms", f"{scale['naive_payload_mb']} MB"]],
        "note": "The plate lookup is a B-tree search on an expression index; what leaves the node is bounded by the request, "
                "not by the size of the table."}
    return {"generated": datetime.now().strftime("%Y-%m-%d %H:%M"), "reference_date": ref.isoformat(),
            "schema": schema, "context": {"pushdown": {"precision": ctx["pushdown with relevance control (ours)"]["precision"],
                                                       "recall": ctx["pushdown with relevance control (ours)"]["recall_tier1"]},
                                          "variants": ctx},
            "selection": sel, "documents": {"final": docs.get("verified at the mediator (ours)", {}) | {
                "p_at_5": docs.get("verified at the mediator (ours)", {}).get("p5")}, "variants": docs},
            "entity_matching": {"final": ents["final"], "detail": ents}, "nlq": qs, "addresses": addr, "fir_refs": firs,
            "scale": scale, "tables": tables}


def to_markdown(out: Dict) -> str:
    """The evaluation as Markdown tables, for the report."""
    def esc(x):
        return str(x).replace("|", "\\|")
    lines = ["# Phase 3 evaluation", "",
             f"Generated {out['generated']} by `python -m phase3.evaluate`, against `gt_phase3.json` "
             f"(the generator's truth, never shipped). Data reference date {out['reference_date']}.", ""]
    for title, t in out["tables"].items():
        lines += [f"## {title}", "", "| " + " | ".join(t["columns"]) + " |",
                  "|" + "|".join("---" for _ in t["columns"]) + "|"]
        lines += ["| " + " | ".join(esc(c) for c in r) + " |" for r in t["rows"]]
        if t.get("note"):
            lines += ["", t["note"]]
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
