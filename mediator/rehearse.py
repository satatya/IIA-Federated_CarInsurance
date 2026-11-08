#!/usr/bin/env python3
"""
Dress rehearsal of the evaluation (Part B and Phase 3), on one laptop, through
the real federated setup.

    python rehearse.py          (from the mediator folder; about five minutes)
    python rehearse.py --keep   (leave the cluster running afterwards, to look around)

What it does:

1. Unzips the three node bundles from dist/ into a temporary folder and starts
   each node on its own port with its own write token, as a teammate would.
2. Copies this mediator folder next to them, writes a .env pointing at the
   nodes, and starts it.
3. Runs every check the instructor can ask for, Part B's and Phase 3's. Each
   prints PASS or FAIL with the evidence.

Nothing in this folder changes: the nodes and the mediator run on copies.
Every process it started is stopped at the end, even after a failure.
Exit status 0 means every check passed.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import random
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile
from typing import Callable, Dict, List, Optional

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
NODES = ("rto", "insurance", "police")
TABLE = {"rto": "vehicle_register", "insurance": "motor_policy", "police": "theft_and_scrap_register"}
FRESH_WAIT = 2.6          # the mediator probes node versions at most every 2 s

sys.path.insert(0, HERE)
from matching import context, plate_text      # noqa: E402


# ======================================================================
# Processes
# ======================================================================

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def free_port_block(n: int = 6) -> int:
    """A base port with n free ports after it, for the node processes the mediator starts itself."""
    for _ in range(50):
        base = random.randint(20000, 40000)
        try:
            socks = []
            for i in range(n):
                s = socket.socket()
                s.bind(("127.0.0.1", base + i))
                socks.append(s)
            for s in socks:
                s.close()
            return base
        except OSError:
            for s in socks:
                s.close()
    return 28101


def clean_env() -> Dict[str, str]:
    """This shell's environment without any node settings, so only the .env decides."""
    return {k: v for k, v in os.environ.items()
            if not (k.endswith("_NODE_URL") or k.endswith("_NODE_TOKEN") or k in ("NODE_NAME", "NODE_TOKEN"))}


def wait_for(url: str, seconds: float, ok: Callable[[Dict], bool] = lambda d: True) -> Dict:
    end = time.time() + seconds
    last = None
    while time.time() < end:
        try:
            r = requests.get(url, timeout=5)
            if r.status_code == 200:
                data = r.json()
                if ok(data):
                    return data
                last = data
        except (requests.RequestException, ValueError) as exc:
            last = str(exc)
        time.sleep(0.5)
    raise TimeoutError(f"{url} not ready after {seconds:.0f}s (last: {str(last)[:200]})")


class Cluster:
    def __init__(self, root: str):
        self.root = root
        self.procs: Dict[str, subprocess.Popen] = {}
        self.ports: Dict[str, int] = {}
        self.tokens: Dict[str, str] = {}

    def url(self, name: str) -> str:
        return f"http://127.0.0.1:{self.ports[name]}"

    # ---- nodes ----------------------------------------------------------
    def unpack_nodes(self):
        dist = os.path.join(HERE, "dist")
        for name in NODES:
            bundle = os.path.join(dist, f"node-{name}.zip")
            if not os.path.exists(bundle):
                raise SystemExit(f"{bundle} not found: build the cluster first (python cluster_build.py)")
            with zipfile.ZipFile(bundle) as z:
                z.extractall(self.root)
            self.ports[name] = free_port()
            self.tokens[name] = secrets.token_hex(12)

    def start_node(self, name: str):
        env = clean_env()
        env.update(NODE_NAME=name, NODE_TOKEN=self.tokens[name])
        log = open(os.path.join(self.root, f"node-{name}.log"), "ab")
        self.procs[name] = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "node_api:app", "--host", "127.0.0.1",
             "--port", str(self.ports[name]), "--log-level", "warning"],
            cwd=os.path.join(self.root, f"node-{name}"), env=env, stdout=log, stderr=subprocess.STDOUT)
        wait_for(f"{self.url(name)}/health", 60)

    # ---- mediator ---------------------------------------------------------
    def prepare_mediator(self):
        repo = os.path.join(self.root, "repo")
        dst = os.path.join(repo, "mediator")
        shutil.copytree(HERE, dst, ignore=shutil.ignore_patterns(
            "dist", "venv", ".venv", "__pycache__", "cleansing.db", "*.log", ".env", "node_modules"))
        vibe = os.path.join(os.path.dirname(HERE), "vibe")
        if os.path.isdir(vibe):
            shutil.copytree(vibe, os.path.join(repo, "vibe"))
        lines = ["# written by rehearse.py"]
        for name in NODES:
            lines += [f"{name.upper()}_NODE_URL={self.url(name)}", f"{name.upper()}_NODE_TOKEN={self.tokens[name]}"]
        with open(os.path.join(dst, ".env"), "w") as fh:
            fh.write("\n".join(lines) + "\n")
        self.mediator_dir = dst
        self.ports["mediator"] = free_port()

    def start_mediator(self):
        env = clean_env()
        env.setdefault("IIA_MATCHER_MODE", "lexical")
        env["P3_PORT_BASE"] = str(free_port_block())      # Phase 3's local nodes, clear of a running mediator
        log = open(os.path.join(self.root, "mediator.log"), "ab")
        self.procs["mediator"] = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1",
             "--port", str(self.ports["mediator"]), "--log-level", "warning"],
            cwd=self.mediator_dir, env=env, stdout=log, stderr=subprocess.STDOUT)
        wait_for(f"{self.url('mediator')}/health", 240, lambda d: d.get("status") == "healthy")
        wait_for(f"{self.url('mediator')}/api/v2/status", 240, lambda d: d.get("ready") and not d.get("warming"))
        wait_for(f"{self.url('mediator')}/api/v3/status", 120,
                 lambda d: all(v.get("ok") for v in d.get("nodes", {}).values()))

    # ---- stopping -----------------------------------------------------------
    def stop(self, name: str):
        p = self.procs.pop(name, None)
        if p is None:
            return
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(5)

    def stop_all(self):
        for name in list(self.procs):
            self.stop(name)


# ======================================================================
# Talking to the mediator and the nodes
# ======================================================================

class API:
    def __init__(self, cluster: Cluster):
        self.c = cluster
        self.base = cluster.url("mediator")

    def get(self, path, **params):
        r = requests.get(self.base + path, params=params, timeout=180)
        r.raise_for_status()
        return r.json()

    def post(self, path, body=None):
        r = requests.post(self.base + path, json=body if body is not None else {}, timeout=300)
        r.raise_for_status()
        return r.json()

    def put(self, path, body):
        r = requests.put(self.base + path, json=body, timeout=120)
        r.raise_for_status()
        return r.json()

    def delete(self, path):
        r = requests.delete(self.base + path, timeout=120)
        r.raise_for_status()
        return r.json()

    def node_sql(self, node: str, query: str, params: Optional[Dict] = None, write: bool = False) -> Dict:
        """What a teammate does on their own laptop: query or change their database directly."""
        headers = {"X-Node-Token": self.c.tokens[node]} if write else {}
        r = requests.post(f"{self.c.url(node)}/sql", json={"query": query, "params": params or {}},
                          headers=headers, timeout=30)
        data = r.json()
        if not data.get("success"):
            raise RuntimeError(f"{node}: {data.get('error')}")
        return data

    def node_pk(self, node: str) -> str:
        schema = requests.get(f"{self.c.url(node)}/schema", timeout=15).json()
        return schema["tables"][TABLE[node]]["primary_key"][0]

    def node_row(self, node: str, key_col: str, key) -> Optional[Dict]:
        rows = self.node_sql(node, f'SELECT * FROM {TABLE[node]} WHERE "{key_col}" = :k', {"k": key})["rows"]
        return rows[0] if rows else None


# ======================================================================
# Checks
# ======================================================================

class Report:
    def __init__(self):
        self.results: List[Dict] = []

    def check(self, title: str, ok: bool, evidence: str):
        self.results.append({"title": title, "ok": bool(ok), "evidence": evidence})
        mark = "PASS" if ok else "FAIL"
        print(f"  [{mark}] {title}\n         {evidence}", flush=True)
        return ok

    def crashed(self, title: str, exc: BaseException):
        self.results.append({"title": title, "ok": False, "evidence": f"{type(exc).__name__}: {exc}"})
        print(f"  [FAIL] {title}\n         {type(exc).__name__}: {exc}", flush=True)
        traceback.print_exc(limit=3)

    @property
    def failed(self) -> int:
        return sum(1 for r in self.results if not r["ok"])


def norm(x) -> str:
    return plate_text.normalise(x) or ""


def misread_examples(mediator_dir: str, n: int = 3) -> List[Dict]:
    """Camera reads the OCR got wrong, of registered vehicles, from the build's ground truth."""
    with open(os.path.join(mediator_dir, "ground_truth.json")) as fh:
        gt = json.load(fh)
    reg = {norm(r[0]) for r in sqlite3.connect(os.path.join(mediator_dir, "rto.db")).execute(
        "SELECT registration_mark FROM vehicle_register")}
    con = sqlite3.connect(os.path.join(mediator_dir, "camera.db"))
    rows = {str(r[0]): r for r in con.execute(
        "SELECT read_id, observed_mark, seen_colour, seen_make, seen_model, seen_type, frame_ref FROM anpr_read")}
    out = []
    for rid, g in gt["reads"].items():
        r = rows.get(rid)
        if not r or g.get("kind") != "genuine" or g["true_plate"] not in reg:
            continue
        rec = norm(r[1])
        if rec and rec != g["true_plate"] and plate_text.is_valid(rec) and r[6]:
            out.append({"read": int(rid), "recorded": rec, "truth": g["true_plate"], "colour": r[2], "make": r[3],
                        "model": r[4], "type": r[5], "frame": r[6]})
    random.Random(7).shuffle(out)
    return out[:n]


def known(x) -> Optional[str]:
    return None if x is None or str(x).upper() in ("UNKNOWN", "") else x


def check_federation(api: API, rep: Report):
    fed = api.get("/api/v1/federation")
    remote = sorted(s["source"] for s in fed["sources"] if s["placement"] == "remote")
    rep.check("Federation: three remote nodes answer, one build id",
              remote == sorted(NODES) and not fed["unreachable"] and fed["build_consistent"],
              f"remote {remote}, unreachable {fed['unreachable']}, build ids {fed['build_ids']}")


# ======================================================================
# Phase 3: context across the databases, and the documents
# ======================================================================

def p3_examples() -> List[Dict]:
    with open(os.path.join(HERE, "phase3", "examples.json")) as fh:
        return json.load(fh)


def check_phase3(api: API, rep: Report):
    from phase3.evaluate import LOOKUP, Truth
    truth = Truth(HERE)
    ex = {e["q"].split()[0].lower() + ":" + str(i): e["q"] for i, e in enumerate(p3_examples())}
    qs = list(ex.values())
    # 1. tables and FK-PK edges, from the nodes themselves
    sizes, edges, discovered = {}, {}, []
    for n in ("rto", "insurance", "police", "camera", "mot"):
        g = api.get(f"/api/v3/graph/{n}")
        sizes[n], edges[n] = len(g["tables"]), len(g["edges"])
        discovered += [f"{n}: {e['from']}.{e['from_col']} -> {e['to']}.{e['to_col']}" for e in g["edges"]
                       if e["kind"] == "discovered"]
    rep.check("Phase 3: every agency database has 4+ tables joined by FK-PK",
              all(v >= 4 for v in sizes.values()) and all(v >= 3 for v in edges.values()),
              f"tables {sizes}; FK-PK edges {edges}")
    rep.check("Phase 3: a node discovers an undeclared foreign key from its own data",
              any("case_ref -> fir.fir_no" in d for d in discovered), "; ".join(discovered))
    st = api.get("/api/v3/status")["nodes"]
    where = {n: (v["where"], v["ok"]) for n, v in st.items()}
    rep.check("Phase 3: the three agencies answer from their own machines, camera/MoT/web from local node processes",
              all(st[n]["ok"] and st[n]["where"] == "teammate's laptop" for n in NODES)
              and all(st[n]["ok"] and st[n]["where"] == "this laptop" for n in ("camera", "mot", "web")),
              f"{where}")
    # 2. one plate, federated, context beyond it, related to it
    q = qs[0]
    res = api.post("/api/v3/ask", {"question": q})
    seed = res["seed_keys"]["plate"][0]
    others = [v["plate"] for v in res["vehicles"] if v["plate"] != seed]
    ok_calls = all(e.get("ok") for e in res["trace"] if e.get("round", 0) >= 1)
    st_ = res["stats"]
    rep.check(f"Phase 3: '{q}' is pushed to the nodes and the context grows beyond the plate",
              len(res["rounds"]) >= 2 and others and ok_calls and st_["rows_shipped"] * 50 < st_["rows_held_by_nodes"]["total"],
              f"{len(res['rounds'])} rounds, {st_['calls']} sub-queries, {st_['rows_shipped']} rows shipped of "
              f"{st_['rows_held_by_nodes']['total']} held; also found {others[:3]}")
    t1, t2 = truth.tiers(seed)
    got = {(r["node"], r["table"], r["pk"]) for r in res["rows"] if (r["node"], r["table"]) not in LOOKUP}
    prec = len(got & (t1 | t2)) / len(got) if got else 0
    rec = len(got & t1) / len(t1) if t1 else 0
    rep.check("Phase 3: the accumulated context is about the question (against the generator's truth)",
              prec >= 0.85 and rec >= 0.85, f"precision {prec:.2f}, recall {rec:.2f} over {len(got)} rows")
    docs = res["documents"]["integrated"]
    rel = truth.doc_relevance(seed)
    dprec = sum(1 for d in docs if d["doc_id"] in rel) / len(docs) if docs else 0
    rep.check("Phase 3: documents searched at the nodes with the context are verified and integrated",
              len(docs) >= 3 and dprec >= 0.8 and len({d["node"] for d in docs}) >= 2,
              f"{len(docs)} integrated from {sorted({d['node'] for d in docs})}; {dprec:.2f} relevant; kinds "
              f"{sorted({d['kind'] for d in docs})[:6]}")
    # 3. no key: selection, semi-join, a condition across sources
    q = next(x for x in qs if x.lower().startswith("stolen"))
    res = api.post("/api/v3/ask", {"question": q})
    steps = (res.get("selection") or {}).get("steps", [])
    model = res["seed"]["filters"].get("model")
    stolen = {i["vehicles"][0] for i in truth.g3["firs"].values() if i["kind"] == "theft"}
    want = {p for p in stolen if truth.gt["vehicles"].get(p, {}).get("model") == model and p in truth.rows_of
            and any(k[1] == "vehicle_register" for k in truth.rows_of[p])}
    got = set(res["seed_keys"].get("plate", []))
    rep.check(f"Phase 3: '{q}' runs as a semi-join and the cross-source condition is checked",
              any(s.get("semi_join") for s in steps) and got == want and (res.get("relation") or {}),
              f"steps {[(s['step'], s['node'], s.get('matched'), s.get('plates_kept')) for s in steps]}; "
              f"found {sorted(got)} (truth {sorted(want)}); {res.get('relation')}")
    # 4. a hit and run: partial plate + camera reads near the time and place
    q = next((x for x in qs if x.lower().startswith("hit and run")), None)
    if q:
        res = api.post("/api/v3/ask", {"question": q})
        found = [f for f in res["findings"] if f["kind"] == "possible_offender"]
        truth_plates = {h["true_plate"] for h in truth.g3["hit_and_run"]}
        rep.check(f"Phase 3: '{q}' -- a witness's partial plate is matched to a camera read near the time and place",
                  any(f["plate"] in truth_plates for f in found),
                  found[0]["text"] if found else f"no candidate; findings {[f['kind'] for f in res['findings']][:6]}")
    # 5. an insurer's FIR reference, read by RDR, joined to the police record
    q = next((x for x in qs if x.lower().startswith("accidents")), None)
    if q:
        res = api.post("/api/v3/ask", {"question": q})
        conf = [f for f in res["findings"] if f["kind"] == "claim_fir_confirmed"]
        rep.check(f"Phase 3: '{q}' -- the insurer's free-text FIR reference is read and joined to the police FIR",
                  bool(conf), conf[0]["text"] if conf else "no claim tied to an FIR")
    # 6. knowledge acquisition: a rule for a misread case changes that case only
    case = "is it fine if my challan was paid?"
    before = [t for t in api.get("/api/v3/parse", q=case)["tokens"] if t["text"] == "fine"][0]["tag"]
    api.post("/api/v3/rdr/rule", {"tree": "QUESTION", "at": "Q3d", "branch": "else",
                                  "tests": [["low", "==", "fine"], ["prev.low", "==", "it"]], "then": "STOP",
                                  "because": case})
    after = [t for t in api.get("/api/v3/parse", q=case)["tokens"] if t["text"] == "fine"][0]["tag"]
    other = [t for t in api.get("/api/v3/parse", q="pending fines of stolen cars")["tokens"] if t["text"] == "fines"][0]["tag"]
    rep.check("Phase 3: an RDR exception added for a misread question fixes it and leaves other questions alone",
              before.startswith("INTENT") and after == "STOP" and other.startswith("INTENT"),
              f"'fine' in '{case}': {before} -> {after}; 'fines' in 'pending fines of stolen cars' stays {other}")


def check_matching(api: API, rep: Report, examples: List[Dict]):
    for ex in examples:
        res = api.post("/api/v2/match/plate", {"text": ex["recorded"], "colour": known(ex["colour"]),
                                               "make": known(ex["make"]), "model": known(ex["model"]),
                                               "type": known(ex["type"])})
        top = res["candidates"][0] if res["candidates"] else {}
        rep.check(f"Rubric 1: typed misread {ex['recorded']} (read {ex['read']}) ranks the true vehicle first",
                  top.get("plate") == ex["truth"],
                  f"top {top.get('plate')} p={top.get('probability')}, truth {ex['truth']}, decision "
                  f"{res['decision']}, {len(res.get('candidate_plates') or res['candidates'])} vehicles scored, "
                  f"P(none)={res['none_probability']}")
    ex = examples[0]
    with open(os.path.join(api.c.mediator_dir, ex["frame"]), "rb") as fh:
        b64 = base64.b64encode(fh.read()).decode()
    res = api.post("/api/v2/match/image", {"image_base64": b64, "colour": known(ex["colour"]),
                                           "make": known(ex["make"]), "model": known(ex["model"])})
    passes = [p.get("text") for p in res["ocr"]["passes"]]
    top = res["candidates"][0] if res["candidates"] else {}
    rep.check(f"Rubric 1: the scanned image of read {ex['read']} ranks the true vehicle first",
              top.get("plate") == ex["truth"],
              f"OCR passes {passes}; top {top.get('plate')} p={top.get('probability')}; truth {ex['truth']}; "
              f"decision {res['decision']}")
    rev = api.get(f"/api/v2/match/vehicle/{ex['truth']}/reads")
    ids = [r["read_id"] for r in rev["approximate"]]
    hit = next((r for r in rev["approximate"] if str(r["read_id"]) == str(ex["read"])), None)
    rep.check(f"Rubric 1 vice versa: {ex['truth']}'s page lists read {ex['read']} as an approximate sighting",
              hit is not None,
              f"{len(rev['exact'])} exact and {len(ids)} approximate reads; read {ex['read']} "
              + (f"recorded '{hit['recorded']}' with P={hit['probability']}" if hit else "not listed"))


def settle(api: API, rounds: int = 3) -> Dict:
    """Apply every automatic fix, then accept every review's highlighted option, as the UI's buttons do."""
    applied = accepted = 0
    for _ in range(rounds):
        res = api.post("/api/v2/quality/apply", {"ids": None})
        applied += res["applied"]
        scan = api.get("/api/v2/quality/scan")
        reviews = [i for i in scan["issues"] if i["decision"] == "REVIEW"]
        for i in reviews:
            choice = i.get("recommended") or "keep"
            r = api.post(f"/api/v2/quality/review/{i['id']}",
                         {"option": choice, "note": "rehearsal: the highlighted (recommended) option"})
            accepted += bool(r.get("ok", True))
        scan = api.get("/api/v2/quality/scan")
        if scan["summary"]["auto_fixable"] == 0 and scan["summary"]["needs_review"] == 0:
            break
    return {"applied": applied, "accepted": accepted, "summary": scan["summary"]}


def check_cleansing(api: API, rep: Report):
    first = api.get("/api/v2/quality/scan")["summary"]
    print(f"         first scan: {first['open_anomalies']} anomalies ({first['auto_fixable']} automatic, "
          f"{first['needs_review']} review), {first['open_findings']} findings; by code {first['by_code']}")
    done = settle(api)
    s = done["summary"]
    rep.check("Rubric 2: after the automatic fixes and the reviews, a re-scan finds no anomaly",
              s["open_anomalies"] == 0,
              f"{done['applied']} fixes applied, {done['accepted']} reviews decided; now {s['open_anomalies']} "
              f"anomalies, {s['open_findings']} findings (facts such as lapsed cover), by code {s['by_code']}")
    log = api.get("/api/v2/quality/log", limit=10000)["changes"]
    remote = [c for c in log if c["source"] in NODES and c["op"] == "update" and not c.get("undone_at")]
    if not remote:
        rep.check("Rubric 2: a fix reached a node", False, "no applied change on a remote source in the audit log")
        return
    by_source = {}
    for c in remote:
        by_source.setdefault(c["source"], c)
    for source, c in sorted(by_source.items()):
        pk = api.node_pk(source)
        key = next((ch["new"] for ch in c["changes"] if ch["column"] == pk), c["key"])
        row = api.node_row(source, pk, key)
        bad = [ch for ch in c["changes"] if not row or row.get(ch["column"]) != ch["new"]]
        ch = c["changes"][0]
        rep.check(f"Rubric 2: a fix really reached the {source} node (read back from the node itself)",
                  row is not None and not bad,
                  f"change {c['change_id']} ({c['code']}) on {source} {c['key']}: {ch['column']} "
                  f"'{ch['old']}' -> '{ch['new']}'; the node holds '{row.get(ch['column']) if row else None}'")


def find_issue(api: API, pred) -> Optional[Dict]:
    for i in api.get("/api/v2/quality/scan")["issues"]:
        if pred(i):
            return i
    return None


def typo(plate: str, rng: random.Random) -> str:
    """A keyboard slip: two neighbouring characters swapped, still a plate-shaped string."""
    for _ in range(50):
        i = rng.randrange(len(plate) - 1)
        if plate[i] != plate[i + 1] and plate[i].isdigit() and plate[i + 1].isdigit():
            return plate[:i] + plate[i + 1] + plate[i] + plate[i + 2:]
    return plate[:-1] + ("1" if plate[-1] != "1" else "2")


def check_insert_policy(api: API, rep: Report, rng: random.Random) -> Optional[Dict]:
    """A teammate inserts a policy with a mistyped plate on the insurance laptop."""
    rto = api.node_sql("rto", "SELECT registration_mark, holder_name, frame_serial, maker, model_name "
                              "FROM vehicle_register")["rows"]
    pols = api.node_sql("insurance", "SELECT insured_vehicle_no FROM motor_policy")["rows"]
    insured = {norm(p["insured_vehicle_no"]) for p in pols}
    v = next(r for r in sorted(rto, key=lambda r: r["registration_mark"]) if norm(r["registration_mark"]) in insured)
    truth = norm(v["registration_mark"])
    registered = {norm(r["registration_mark"]) for r in rto}
    bad = typo(truth, rng)
    while bad in registered or not plate_text.is_valid(bad):
        bad = typo(truth, rng)
    template = api.node_sql("insurance", "SELECT * FROM motor_policy WHERE policy_ref = "
                                         "(SELECT MAX(policy_ref) FROM motor_policy)")["rows"][0]
    ref = "POL-R" + secrets.token_hex(3).upper()
    row = dict(template, policy_ref=ref, insured_vehicle_no=plate_text.format_as(bad, "spaced"),
               insured_name=v["holder_name"],
               chassis_no=v["frame_serial"], vehicle_desc=f"{v['maker']} {v['model_name']}",
               cover_from="2026-01-01", cover_upto="2026-12-31", policy_state="Active")
    cols = ", ".join(f'"{k}"' for k in row)
    binds = ", ".join(f":{k}" for k in row)
    api.node_sql("insurance", f"INSERT INTO motor_policy ({cols}) VALUES ({binds})", row, write=True)
    time.sleep(FRESH_WAIT)
    issue = find_issue(api, lambda i: i["source"] == "insurance" and str(i["key"]) == ref
                       and any(norm(c["new"]) == truth for c in i["changes"]))
    if issue is None:
        issue = find_issue(api, lambda i: i["source"] == "insurance" and str(i["key"]) == ref)
    rep.check(f"Insert: a policy for {truth} typed as '{row['insured_vehicle_no']}' on the insurance node is noticed "
              f"without a restart, and the right plate proposed",
              issue is not None and any(norm(c["new"]) == truth for c in issue["changes"]),
              (f"issue {issue['id']} {issue['code']} {issue['decision']}: {issue['explanation'][:160]}" if issue
               else "no issue raised for the new policy"))
    if not issue:
        return None
    if issue["decision"] == "AUTO":
        res = api.post("/api/v2/quality/apply", {"ids": [issue["id"]]})
    else:
        res = api.post(f"/api/v2/quality/review/{issue['id']}", {"option": issue.get("recommended") or "keep"})
    now = api.node_sql("insurance", "SELECT insured_vehicle_no FROM motor_policy WHERE policy_ref = :r",
                       {"r": ref})["rows"]
    got = now[0]["insured_vehicle_no"] if now else None
    rep.check("Insert: the fix landed on the insurance node", norm(got) == truth,
              f"node row {ref} now reads '{got}' ({json.dumps(res)[:120]})")
    return {"ref": ref, "truth": truth, "typed": row["insured_vehicle_no"]}


def check_modify_colour(api: API, rep: Report):
    """A teammate changes a vehicle's colour in the register; the cameras disagree."""
    con = sqlite3.connect(os.path.join(api.c.mediator_dir, "camera.db"))
    seen: Dict[str, List[str]] = {}
    for mark, colour, status in con.execute("SELECT observed_mark, seen_colour, cleanse_status FROM anpr_read"):
        if status in ("as_recorded", "confirmed", "corrected") and known(colour):
            seen.setdefault(norm(mark), []).append(context.colour_family(colour))
    con.close()
    rto = {norm(r["registration_mark"]): r for r in api.node_sql(
        "rto", "SELECT registration_mark, body_colour FROM vehicle_register")["rows"]}
    pick = None
    for plate, cols in sorted(seen.items()):
        reg = rto.get(plate)
        if reg and len(cols) >= 3 and all(c == context.colour_family(reg["body_colour"]) for c in cols):
            pick = (plate, reg, cols[0])
            break
    if not pick:
        rep.check("Modify: register colour contradicted by the cameras", False, "no vehicle with three agreeing sightings")
        return
    plate, reg, fam = pick
    new = "BRIGHT YELLOW" if fam != "YELLOW" else "JET BLACK"
    api.node_sql("rto", "UPDATE vehicle_register SET body_colour = :c WHERE registration_mark = :m",
                 {"c": new, "m": reg["registration_mark"]}, write=True)
    time.sleep(FRESH_WAIT)
    issue = find_issue(api, lambda i: i["source"] == "rto" and norm(str(i["key"])) == plate
                       and any(c.get("attribute") == "colour" for c in i["changes"]))
    proposed = next((c["new"] for c in issue["changes"] if c.get("attribute") == "colour"), None) if issue else None
    rep.check(f"Modify: {plate}'s register colour changed {reg['body_colour']} -> {new} on the RTO node; cleansing "
              f"proposes the colour the cameras saw",
              issue is not None and context.colour_family(proposed) == fam,
              (f"issue {issue['id']} {issue['decision']}: {issue['explanation'][:200]}" if issue else "no issue raised"))
    if issue:
        if issue["decision"] == "AUTO":
            api.post("/api/v2/quality/apply", {"ids": [issue["id"]]})
        else:
            api.post(f"/api/v2/quality/review/{issue['id']}", {"option": issue.get("recommended") or "apply"})
        got = api.node_sql("rto", "SELECT body_colour FROM vehicle_register WHERE registration_mark = :m",
                           {"m": reg["registration_mark"]})["rows"][0]["body_colour"]
        rep.check("Modify: the register colour is repaired on the RTO node", context.colour_family(got) == fam,
                  f"the node now holds '{got}'")


def check_insert_read(api: API, rep: Report, rng: random.Random):
    """The instructor adds a noisy camera read, with what the camera saw."""
    rto = api.node_sql("rto", "SELECT registration_mark, maker, model_name, body_colour FROM vehicle_register")["rows"]
    lookalike = {"0": "O", "1": "I", "8": "B", "5": "S", "2": "Z", "6": "G"}
    for v in sorted(rto, key=lambda r: r["registration_mark"])[37:]:
        truth = norm(v["registration_mark"])
        digits = [i for i, ch in enumerate(truth) if ch in lookalike and i >= len(truth) - 4]
        if digits:
            i = digits[0]
            noisy = truth[:i] + lookalike[truth[i]] + truth[i + 1:]
            break
    make, model = context.parse_vehicle(v["model_name"], make_hint=v["maker"])
    res = api.post("/api/v2/camera/read", {"text": noisy, "place": "Rehearsal gantry",
                                           "colour": context.colour_family(v["body_colour"]),
                                           "make": make, "model": model})
    rid = res["read_id"]
    issue = find_issue(api, lambda i: i["source"] == "camera" and str(i["key"]) == str(rid))
    best = None
    if issue:
        best = next((c["new"] for c in issue["changes"] if c.get("attribute") == "vehicle_mark"), None)
        if best is None and issue.get("options"):
            best = next((o["id"].split(":", 1)[1] for o in issue["options"] if o["id"].startswith("plate:")), None)
    rep.check(f"Insert: a camera read '{noisy}' of a {context.colour_family(v['body_colour'])} {make} {model} is "
              f"attributed to {truth}", issue is not None and norm(best) == truth,
              (f"read {rid}: issue {issue['id']} {issue['decision']} -> {best}: {issue['explanation'][:160]}"
               if issue else f"read {rid}: no issue raised"))
    # the same, from an image the instructor scans
    try:
        from matching import plate_render
        img, _ = plate_render.render_plate(truth, "poor", seed=4242)
        b64 = base64.b64encode(plate_render.to_jpeg_bytes(img)).decode()
        res = api.post("/api/v2/camera/read", {"image_base64": b64, "place": "Rehearsal gantry",
                                               "colour": context.colour_family(v["body_colour"]),
                                               "make": make, "model": model})
        row = api.get(f"/api/v2/camera/read/{res['read_id']}")
        issue = find_issue(api, lambda i: i["source"] == "camera" and str(i["key"]) == str(res["read_id"]))
        status = row.get("quality_status")
        ok = norm(row.get("vehicle_mark")) == truth and (issue is None or any(
            norm(c.get("new")) == truth for c in issue["changes"]) or issue["decision"] == "FINDING")
        rep.check(f"Insert: a camera read from a scanned image of {truth} is read and matched",
                  ok, f"read {res['read_id']} OCR recorded '{res['recorded']}' (status {status}); "
                      + (f"issue {issue['decision']}: {issue['explanation'][:120]}" if issue else "no anomaly: exact"))
    except ImportError as exc:
        rep.check("Insert: a camera read from a scanned image", False, f"OCR unavailable: {exc}")


def check_delete_vehicle(api: API, rep: Report):
    """A teammate deletes a registered vehicle that cameras saw under a misread plate."""
    log = api.get("/api/v2/quality/log", limit=10000)["changes"]
    rto = api.node_sql("rto", "SELECT * FROM vehicle_register")["rows"]
    by_plate = {norm(r["registration_mark"]): r for r in rto}
    target = None
    for c in log:
        if c["source"] != "camera" or c.get("undone_at"):
            continue
        new_mark = next((ch["new"] for ch in c["changes"] if ch.get("attribute") == "vehicle_mark"), None)
        old_mark = next((ch["old"] for ch in c["changes"] if ch.get("attribute") == "vehicle_mark"), None)
        plate = norm(new_mark)
        if plate and plate != norm(old_mark) and plate in by_plate:
            target = (plate, by_plate[plate], c["key"])
            break
    if target is None:
        rep.check("Delete: a registered vehicle with corrected reads", False, "no corrected read found in the log")
        return None
    plate, row, read_id = target
    api.node_sql("rto", "DELETE FROM vehicle_register WHERE registration_mark = :m",
                 {"m": row["registration_mark"]}, write=True)
    time.sleep(FRESH_WAIT)
    res = api.post("/api/v2/match/plate", {"text": plate})
    still = [c["plate"] for c in res["candidates"] if c["plate"] == plate]
    rep.check(f"Delete: {plate} deleted on the RTO node no longer resolves",
              not res.get("registered_exactly") and not still,
              f"registered_exactly={res.get('registered_exactly')}, top now "
              f"{(res['candidates'][0]['plate'] if res['candidates'] else None)}, decision {res['decision']}")
    issue = find_issue(api, lambda i: i["source"] == "camera" and str(i["key"]) == str(read_id))
    rep.check(f"Delete: read {read_id}, which cleansing had corrected to {plate}, is examined again",
              issue is not None,
              (f"issue {issue['id']} {issue['code']} {issue['decision']}: {issue['explanation'][:180]}"
               if issue else "no issue raised"))
    return {"row": row}


def restore_vehicle(api: API, row: Dict):
    cols = ", ".join(f'"{k}"' for k in row)
    binds = ", ".join(f":{k}" for k in row)
    api.node_sql("rto", f"INSERT INTO vehicle_register ({cols}) VALUES ({binds})", row, write=True)


def check_undo(api: API, rep: Report, policy: Optional[Dict]):
    log = api.get("/api/v2/quality/log", limit=10000)["changes"]
    live = [x for x in log if x["source"] in NODES and x["op"] == "update" and not x.get("undone_at")]
    c = next((x for x in live if policy and str(x["key"]) == policy["ref"]), None) or (live[0] if live else None)
    if c is None:
        rep.check("Undo: a node change is reverted", False, "nothing to undo")
        return
    res = api.post(f"/api/v2/quality/undo/{c['change_id']}")
    pk = api.node_pk(c["source"])
    row = api.node_row(c["source"], pk, next((ch["old"] for ch in c["changes"] if ch["column"] == pk), c["key"]))
    ch = c["changes"][0]
    got = row.get(ch["column"]) if row else None
    rep.check(f"Undo: change {c['change_id']} on {c['source']} {c['key']} is reverted on the node",
              bool(res.get("ok")) and got == ch["old"],
              f"{ch['column']} back to '{got}' (the fix had set '{ch['new']}'); {res.get('error') or 'ok'}")


def check_node_down(api: API, rep: Report, cluster: Cluster, plate: str):
    cluster.stop("insurance")
    time.sleep(FRESH_WAIT)
    view = api.get(f"/api/v1/vehicle/{plate}")
    a = view.get("assessment") or {}
    rules = a.get("rules_applied") or a.get("rules") or []
    ok_a = a.get("outcome") == "INSUFFICIENT_EVIDENCE"
    rep.check(f"Node down: with the insurance node stopped, {plate} is not called uninsured",
              ok_a and "UNINSURED" not in json.dumps(a.get("findings") or []),
              f"outcome {a.get('outcome')}; rules {rules}; reasons {str(a.get('reasons') or a.get('abstain_reasons'))[:160]}")
    st = api.get("/api/v2/status")
    scan = api.get("/api/v2/quality/scan")
    ins = [i for i in scan["issues"] if i["source"] == "insurance"]
    rep.check("Node down: cleansing proposes nothing for the unreachable insurance data",
              not ins and "insurance" in (st.get("unavailable") or {}),
              f"unavailable {list((st.get('unavailable') or {}).keys())}; insurance issues {len(ins)}; "
              f"other open anomalies {scan['summary']['open_anomalies']}")
    cluster.start_node("insurance")
    time.sleep(FRESH_WAIT)
    end = time.time() + 40
    while time.time() < end:
        fed = api.get("/api/v1/federation")
        if not fed["unreachable"]:
            break
        time.sleep(2)
    view = api.get(f"/api/v1/vehicle/{plate}")
    a = view.get("assessment") or {}
    st = api.get("/api/v2/status")
    rep.check("Node back: the mediator recovers without a restart",
              not fed["unreachable"] and a.get("outcome") != "INSUFFICIENT_EVIDENCE"
              and "insurance" not in (st.get("unavailable") or {}),
              f"unreachable {fed['unreachable']}; {plate} outcome {a.get('outcome')}")


# ======================================================================
# Main
# ======================================================================

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--keep", action="store_true", help="leave the cluster running at the end (Ctrl+C stops it)")
    args = ap.parse_args(argv)
    # OCR text can hold characters a Windows console cannot print; never crash on them
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    rng = random.Random(21)
    root = tempfile.mkdtemp(prefix="iia-rehearsal-")
    cluster = Cluster(root)
    rep = Report()
    t0 = time.time()
    try:
        print(f"Rehearsal cluster in {root}")
        cluster.unpack_nodes()
        for name in NODES:
            cluster.start_node(name)
            print(f"  node {name:<10} {cluster.url(name)}  (token set)")
        cluster.prepare_mediator()
        print("  mediator   starting (loads the matcher, links identities, scans once)...", flush=True)
        cluster.start_mediator()
        print(f"  mediator   {cluster.url('mediator')}  ready in {time.time() - t0:.0f}s\n")
        api = API(cluster)
        examples = misread_examples(cluster.mediator_dir)
        steps = [
            ("federation", lambda: check_federation(api, rep)),
            ("phase 3", lambda: check_phase3(api, rep)),
            ("matching", lambda: check_matching(api, rep, examples)),
            ("cleansing", lambda: check_cleansing(api, rep)),
        ]
        for title, fn in steps:
            try:
                fn()
            except Exception as exc:                              # noqa: BLE001
                rep.crashed(title, exc)
        policy = None
        try:
            policy = check_insert_policy(api, rep, rng)
        except Exception as exc:                                  # noqa: BLE001
            rep.crashed("insert policy", exc)
        for title, fn in (("modify colour", lambda: check_modify_colour(api, rep)),
                          ("insert camera read", lambda: check_insert_read(api, rep, rng))):
            try:
                fn()
            except Exception as exc:                              # noqa: BLE001
                rep.crashed(title, exc)
        deleted = None
        try:
            deleted = check_delete_vehicle(api, rep)
        except Exception as exc:                                  # noqa: BLE001
            rep.crashed("delete vehicle", exc)
        if deleted:
            restore_vehicle(api, deleted["row"])
        try:
            check_undo(api, rep, policy)
        except Exception as exc:                                  # noqa: BLE001
            rep.crashed("undo", exc)
        try:
            check_node_down(api, rep, cluster, examples[0]["truth"] if examples else "DL06FC1968")
        except Exception as exc:                                  # noqa: BLE001
            rep.crashed("node down", exc)
        print(f"\n{len(rep.results) - rep.failed} of {len(rep.results)} checks passed "
              f"in {time.time() - t0:.0f}s.")
        with open(os.path.join(root, "rehearsal.json"), "w") as fh:
            json.dump(rep.results, fh, indent=1)
        if args.keep:
            print(f"\nCluster left running. Mediator: {cluster.url('mediator')}   Ctrl+C to stop.")
            while True:
                time.sleep(3600)
    except KeyboardInterrupt:
        pass
    except Exception as exc:                                      # noqa: BLE001
        rep.crashed("setting up the cluster", exc)
        for name in ("mediator",) + NODES:
            path = os.path.join(root, f"{'node-' + name if name in NODES else name}.log")
            if os.path.exists(path):
                with open(path, errors="replace") as fh:
                    tail = fh.read()[-1500:]
                print(f"--- last lines of {os.path.basename(path)} ---\n{tail}")
    finally:
        cluster.stop_all()
        if not args.keep:
            shutil.rmtree(root, ignore_errors=True)
    return 1 if rep.failed or not rep.results else 0


if __name__ == "__main__":
    sys.exit(main())
