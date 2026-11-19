"""
The mediator's half of query pushdown: federate a sub-query, accumulate context.

The mediator never pulls a table. It sends each node a small sub-query -- the
anchors of this round plus the key catalogue -- and each node runs it on its
own database and discovers the context around it (node_template/
context_engine.py). What comes back is bounded: the related rows, and the keys
in them that mean something in another database. The mediator merges those
keys, keeps the strong ones, and sends them on to the nodes that hold that
kind of key. That is the context "beyond" the first answer:

    round 1  the user's keys go to every node that can use them
    round 2  keys found in round 1 (the FIR on a claim, the other vehicle in an
             accident, the owner's phone) go to the nodes that have not seen
             them yet
    round 3  the same again, if anything strong enough is left

Relevance decays with every hop at the node and every round here, so what
accumulates stays close to the question.

When a question has no key at all ("pending challans of vehicles stolen in
2026") a selection phase runs first: each condition goes to the node that can
evaluate it, the nodes estimate how many rows match, the most selective runs
first, and its plates restrict the next (a semi-join, so no node ships its
whole match set).
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional, Tuple

import requests

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NODE_DIR = os.path.join(HERE, "node_template")
if NODE_DIR not in sys.path:
    sys.path.insert(0, NODE_DIR)

from matching import plate_text                       # noqa: E402
from node_client import NodeClient, NodeUnreachable, client_for   # noqa: E402

from . import lexicon as L                             # noqa: E402
from . import rdr                                      # noqa: E402
from .schema import KEYMAP                             # noqa: E402

NODES = ("rto", "insurance", "police", "camera", "mot", "web")
REMOTE_CAPABLE = ("rto", "insurance", "police")
TITLES = {"rto": "Regional Transport Office", "insurance": "Insurer consortium", "police": "Police",
          "camera": "Roadside ANPR network", "mot": "Ministry of Transport (PUC & fitness)",
          "web": "News and social media"}
PORT_BASE = int(os.environ.get("P3_PORT_BASE", "8101"))
PORTS = {"camera": 0, "mot": 1, "web": 2, "rto": 3, "insurance": 4, "police": 5}

# How strongly a key carried to another database still ties a row to the question.
KEY_WEIGHT = {"plate": 0.9, "fir": 0.9, "challan": 0.9, "claim": 0.9, "policy": 0.85, "read": 0.85,
              "chassis": 0.95, "engine": 0.9, "phone": 0.75, "email": 0.7, "person": 0.65}
ROUND_DECAY = 0.85
KEY_MIN = 0.28                      # a key weaker than this is not carried to the next round
PER_TYPE = {"plate": 10, "person": 6, "phone": 6, "fir": 10, "challan": 12, "claim": 10, "policy": 10,
            "read": 24, "chassis": 4, "engine": 4, "email": 4}
CONTEXT_REQ = {"hops": 2, "decay": 0.7, "min_score": 0.15, "limit": 90, "fanout_cap": 25}


# ======================================================================
# The nodes this laptop runs itself
# ======================================================================
class LocalNodes:
    """Camera, MoT and the web corpus -- and any agency with no URL in .env --
    run as separate node processes on this laptop, queried over HTTP exactly
    like the teammates' nodes."""

    def __init__(self, here: str = HERE):
        self.here = here
        # which mediator folder a running node belongs to: a node left running by
        # another copy (a rehearsal, an old unzip) holds other data and is never reused
        import hashlib
        self.instance = hashlib.sha1(os.path.abspath(here).encode()).hexdigest()[:10]
        self.procs: Dict[str, subprocess.Popen] = {}
        self.urls: Dict[str, str] = {}
        self.errors: Dict[str, str] = {}
        self.lock = threading.Lock()
        os.makedirs(os.path.join(here, "logs"), exist_ok=True)

    def url(self, name: str) -> str:
        return f"http://127.0.0.1:{PORT_BASE + PORTS[name]}"

    def _healthy(self, name: str) -> bool:
        try:
            r = requests.get(self.url(name) + "/health", timeout=1.5)
            return r.ok and r.json().get("node") == name and r.json().get("instance") == self.instance
        except Exception:                                           # noqa: BLE001
            return False

    def ensure(self, name: str, wait: float = 25.0) -> Optional[str]:
        with self.lock:
            if name in self.urls and (name not in self.procs or self.procs[name].poll() is None):
                return self.urls[name]
            db = os.path.join(self.here, f"{name}.db")
            if not os.path.exists(db):
                self.errors[name] = f"{name}.db not found"
                return None
            if self._healthy(name):                 # left running by an earlier mediator
                self.urls[name] = self.url(name)
                return self.urls[name]
            env = dict(os.environ)
            env.update({"NODE_NAME": name, "NODE_DB": db, "NODE_MIN_ROWS": "1", "NODE_INSTANCE": self.instance,
                        "NODE_DOCS": os.path.join(self.here, "phase3_docs", name),
                        "NODE_LOG": os.path.join(self.here, "logs", f"node-{name}.log"),
                        "NODE_MANIFEST": os.path.join(self.here, "manifest.json")})
            env.pop("NODE_TOKEN", None)
            port = PORT_BASE + PORTS[name]
            log = open(os.path.join(self.here, "logs", f"node-{name}.out"), "a")
            self.procs[name] = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "node_api:app", "--host", "127.0.0.1", "--port", str(port),
                 "--log-level", "warning"], cwd=NODE_DIR, env=env, stdout=log, stderr=subprocess.STDOUT)
        deadline = time.time() + wait
        while time.time() < deadline:
            if self.procs[name].poll() is not None:
                self.errors[name] = f"node process exited (see logs/node-{name}.out)"
                return None
            if self._healthy(name):
                self.urls[name] = self.url(name)
                self.errors.pop(name, None)
                return self.urls[name]
            time.sleep(0.3)
        self.errors[name] = "node did not answer within 25 s"
        return None

    def stop(self):
        for p in self.procs.values():
            if p.poll() is None:
                p.terminate()
        for p in self.procs.values():
            try:
                p.wait(timeout=5)
            except Exception:                                       # noqa: BLE001
                p.kill()
        self.procs.clear()
        self.urls.clear()


class Phase3Nodes:
    """Where each of the six Phase 3 nodes is, and a client for it."""

    def __init__(self, local: LocalNodes):
        self.local = local
        self._clients: Dict[str, NodeClient] = {}

    def is_remote(self, name: str) -> bool:
        return name in REMOTE_CAPABLE and bool(os.environ.get(f"{name.upper()}_NODE_URL", "").strip())

    def client(self, name: str) -> Optional[NodeClient]:
        if self.is_remote(name):
            return client_for(name)
        url = self.local.ensure(name)
        if not url:
            return None
        c = self._clients.get(name)
        if c is None or c.base_url != url:
            c = NodeClient(name, url)
            self._clients[name] = c
        return c

    def start_local(self, one_at_a_time: bool = False):
        names = [n for n in NODES if not self.is_remote(n)]
        if one_at_a_time:                       # gentler on a laptop that is busy starting up
            for n in names:
                self.local.ensure(n)
            return
        for n in names:
            threading.Thread(target=self.local.ensure, args=(n,), daemon=True).start()

    def call(self, name: str, method: str, path: str, payload=None, timeout=(4, 25)) -> Dict:
        c = self.client(name)
        if c is None:
            raise NodeUnreachable(self.local.errors.get(name) or f"{name} node unavailable")
        return c._call(method, path, payload, timeout=timeout)

    def status(self) -> Dict:
        def one(n):
            row = {"node": n, "title": TITLES[n], "where": "teammate's laptop" if self.is_remote(n) else "this laptop",
                   "ok": False}
            try:
                c = self.client(n)
                row["url"] = c.base_url if c else None
                h = self.call(n, "GET", "/health", timeout=(3, 6))
                row.update({"ok": True, "tables": h.get("tables"), "rows": h.get("rows"),
                            "build_id": h.get("build_id"), "phase3": h.get("phase3")})
                if not h.get("phase3"):
                    row["warning"] = ("this node runs the Part B bundle: unzip the Phase 3 bundle "
                                      "(it adds /context and /search)")
            except Exception as exc:                                # noqa: BLE001
                row["error"] = str(exc)
            if self.is_remote(n) and row.get("url"):
                row["url"] = row["url"].split("//")[-1].split(".")[0] + "…"     # never show a full tunnel URL
            return row
        with ThreadPoolExecutor(len(NODES)) as ex:
            return {r["node"]: r for r in ex.map(one, NODES)}


# ======================================================================
# Planning: the user's conditions -> sub-queries per node
# ======================================================================
def _window_bounds(seed):
    w = seed.get("window") or {}
    return w.get("from"), (w.get("to") + " 23:59:59") if w.get("to") else None


def selection_predicates(seed: Dict) -> List[Dict]:
    """Conditions with no key, each as a filter anchor for the node that can evaluate it."""
    f, intents, status = seed.get("filters", {}), seed.get("intents", []), seed.get("status", {})
    since, until = _window_bounds(seed)
    place = f.get("place")
    preds = []

    def place_terms():
        if not place:
            return []
        if place["type"] == "gantry":
            return [place["value"]]
        if place["type"] == "area":
            return [place["value"].replace(" II", "").replace(" I", "")]
        return [place["value"] if place["value"] != "New Delhi" else "Delhi"]

    bound = seed.get("window_intent")

    def add(node, table, where, label, plate_col=None, timed=True, intent=None):
        a = {"type": "filter", "table": table, "where": where, "label": label}
        if timed and (since or until) and (bound is None or bound == intent or intent is None):
            a["since"], a["until"] = since, until
            label = f"{label}, {seed['window'].get('from') or '…'} to {seed['window'].get('to') or '…'}"
            a["label"] = label
        preds.append({"node": node, "anchor": a, "plate_col": plate_col, "label": label})

    pl = place_terms()
    timed_for = lambda intent: (since or until) and (bound is None or bound == intent)   # noqa: E731
    if "theft" in intents:
        if pl or timed_for("theft") or "recovery" in intents:
            where = [["offence_head", "=", "Motor vehicle theft"]]
            if "recovery" in intents:
                where.append(["case_status", "=", "Vehicle recovered"])
            for t in pl:
                where.append(["occurrence_place", "like", t])
            add("police", "fir", where, "thefts" + (f" in {', '.join(pl)}" if pl else ""), intent="theft")
        else:
            # no date or place on the theft: ask the FIR's vehicle list, which has a plate a semi-join can restrict
            add("police", "fir_vehicle", [["vehicle_role", "=", "Stolen vehicle"]], "stolen vehicles (FIRs)",
                plate_col="vehicle_no", timed=False, intent="theft")
    if "accident" in intents:
        if pl or timed_for("accident"):
            where = [["offence_head", "like", "rash driving"]]
            for t in pl:
                where.append(["occurrence_place", "like", t.split(" ")[0] if place and place["type"] == "gantry" else t])
            add("police", "fir", where, "accidents" + (f" near {', '.join(pl)}" if pl else ""), intent="accident")
        else:
            add("police", "fir_vehicle", [["vehicle_role", "in", ["Offending vehicle", "Victim vehicle"]]],
                "vehicles in accidents (FIRs)", plate_col="vehicle_no", timed=False, intent="accident")
    if "challan" in intents:
        where = []
        st = status.get("challan")
        if st == "pending":
            where.append(["challan_status", "in", ["Pending", "Sent to virtual court"]])
        elif st == "paid":
            where.append(["challan_status", "in", ["Paid", "Disposed by court"]])
        for t in pl:
            where.append(["place", "like", t])
        add("police", "challan", where or [["challan_no", "notnull"]],
            f"{st or 'all'} challans" + (f" at {', '.join(pl)}" if pl else ""), plate_col="vehicle_no", intent="challan")
    if "claim" in intents:
        where = []
        st = status.get("claim")
        if st == "settled":
            where.append(["claim_status", "=", "Settled"])
        elif st == "repudiated":
            where.append(["claim_status", "like", "repudiated"])
        elif st == "pending":
            where.append(["claim_status", "in", ["Under survey", "Under investigation", "Approved - repair in progress"]])
        if "theft" in intents:
            where.append(["loss_type", "=", "Theft"])
        elif "accident" in intents:
            where.append(["police_report_no", "notnull"])
        add("insurance", "claim", where or [["claim_no", "notnull"]], f"{st or 'all'} claims", intent="claim")
    if "sighting" in intents and place and place["type"] in ("gantry", "city"):
        gantries = [place["value"]] if place["type"] == "gantry" else \
            [g for g, m in L.GANTRY_META.items() if m[2] == place["value"]]
        if gantries and "accident" not in intents:
            add("camera", "anpr_read", [["gantry_location", "in", gantries]], f"camera reads at {', '.join(gantries)}",
                plate_col="observed_mark", intent="sighting")
    if "inspection" in intents:
        st = status.get("inspection")
        add("mot", "inspection", [["outcome", "=", "Fail"]] if st != "active" else [["outcome", "=", "Pass"]],
            "failed inspections" if st != "active" else "passed inspections", plate_col="subject_vehicle",
            intent="inspection")
    if "scrap" in intents:
        add("police", "theft_and_scrap_register", [["shredded", "=", 1]], "scrapped vehicles",
            plate_col="plate_marking", timed=False)
    vehicle = []
    if f.get("model"):
        vehicle.append(["model_name", "like", f["model"].upper()])
    elif f.get("make"):
        vehicle.append(["maker", "like", f["make"].split()[0].upper()])
    if f.get("colour"):
        vehicle.append(["body_colour", "like", f["colour"]])
    if f.get("body"):
        vehicle.append(["body_type", "=", f["body"]])
    if vehicle:
        desc = " ".join(x for x in [f.get("colour", "").lower(), f.get("model") or f.get("make") or "",
                                    (f.get("body") or "").lower()] if x).strip()
        add("rto", "vehicle_register", vehicle, f"registered {desc or 'vehicles'}", plate_col="registration_mark",
            timed=False)
    return preds


# ======================================================================
# The federator
# ======================================================================
class Federator:
    MAX_SEED_VEHICLES = 12
    MAX_ROUNDS = 3

    def __init__(self, nodes: Phase3Nodes, ref, partb=None):
        self.nodes, self.ref, self.partb = nodes, ref, partb
        self.pool = ThreadPoolExecutor(8)
        self.req_overrides: Dict = {}            # evaluate.py switches relevance control off with this

    # ---- one round of parallel calls ----
    def _context_calls(self, requests_by_node: Dict[str, Dict], round_no: int, qid: str, trace: List):
        def one(item):
            node, req = item
            started = time.perf_counter()
            entry = {"round": round_no, "node": node, "anchors": [
                {"type": a["type"], "label": a.get("label"), "n": len(a.get("values") or []) or None,
                 "weight": round(a.get("weight", 1.0), 2)} for a in req["anchors"]]}
            try:
                res = self.nodes.call(node, "POST", "/context", req)
                entry["ms"] = round((time.perf_counter() - started) * 1000, 1)
                if not res.get("success"):
                    raise RuntimeError(res.get("error"))
                st = res.get("stats", {})
                entry.update({"ok": True, "node_ms": st.get("ms"), "rows_returned": st.get("rows_returned"),
                              "rows_examined": st.get("rows_examined"), "statements": st.get("statements"),
                              "table_rows": sum((st.get("table_rows") or {}).values()),
                              "truncated": st.get("truncated"),
                              "keys": {k: len(v) for k, v in (res.get("keys") or {}).items()},
                              "summaries": res.get("summaries", [])[:5], "plan": res.get("plan", [])[:12],
                              "anchor_counts": res.get("anchors", [])})
                return node, res, entry
            except Exception as exc:                                # noqa: BLE001
                entry.update({"ok": False, "error": str(exc)[:300],
                              "ms": round((time.perf_counter() - started) * 1000, 1)})
                return node, None, entry
        out = {}
        for node, res, entry in self.pool.map(one, list(requests_by_node.items())):
            trace.append(entry)
            if res:
                out[node] = res
        return out

    def _request(self, node: str, anchors: List[Dict], seed: Dict, qid: str, round_no: int, **over) -> Dict:
        req = dict(CONTEXT_REQ)
        req.update(over)
        if round_no >= 1:
            req.update(self.req_overrides)
        req.update({"query_id": qid, "round": round_no, "anchors": anchors, "keymap": KEYMAP.get(node, {}),
                    "terms": self._terms(seed), "window": seed.get("window")})
        return req

    @staticmethod
    def _terms(seed: Dict) -> List[str]:
        words = []
        for intent in seed.get("intents", []):
            words += {"theft": ["theft", "stolen"], "accident": ["rash", "accident", "collision"],
                      "challan": ["pending"] if seed.get("status", {}).get("challan") == "pending" else [],
                      "claim": ["settled"] if seed.get("status", {}).get("claim") == "settled" else [],
                      "recovery": ["recovered"], "scrap": ["scrapped"]}.get(intent, [])
        f = seed.get("filters", {})
        for k in ("model", "colour"):
            if f.get(k):
                words.append(f[k].lower())
        return words

    # ---- selection: conditions without keys ----
    def select(self, seed: Dict, qid: str, trace: List) -> Tuple[List[str], List[Dict]]:
        preds = selection_predicates(seed)
        steps = []
        if not preds:
            return [], steps
        # 1. every node estimates its own match count (nothing shipped)
        def estimate(p):
            try:
                res = self.nodes.call(p["node"], "POST", "/context",
                                      self._request(p["node"], [p["anchor"]], seed, qid, 0, estimate_only=True))
                n = sum(x.get("matched", 0) for x in res.get("estimate", []))
                return p, n, None
            except Exception as exc:                                # noqa: BLE001
                return p, None, str(exc)
        est = list(self.pool.map(estimate, preds))
        for p, n, err in est:
            steps.append({"step": "estimate", "node": p["node"], "label": p["label"], "matched": n, "error": err})
        usable = sorted([(n, p) for p, n, err in est if n is not None], key=lambda x: x[0])
        plates: Optional[set] = None
        for n, p in usable:
            anchor = dict(p["anchor"])
            restricted = False
            if plates is not None and p["plate_col"]:
                anchor["where"] = list(anchor["where"]) + [[p["plate_col"], "plate_in", sorted(plates)]]
                restricted = True
            anchor["cap"] = 2000
            req = self._request(p["node"], [anchor], seed, qid, 0, hops=1, limit=2000, min_score=0.1,
                                keys_only=True, nearest_keys=True)
            started = time.perf_counter()
            try:
                res = self.nodes.call(p["node"], "POST", "/context", req)
            except Exception as exc:                                # noqa: BLE001
                steps.append({"step": "select", "node": p["node"], "label": p["label"], "error": str(exc)})
                continue
            found = {plate_text.normalise(k["value"]) or k["value"] for k in res.get("keys", {}).get("plate", [])}
            found = {x for x in found if any(ch.isdigit() for ch in x)}
            before = len(plates) if plates is not None else None
            plates = found if plates is None else (plates & found)
            st = res.get("stats", {})
            steps.append({"step": "select", "node": p["node"], "label": p["label"], "matched": n,
                          "restricted_by": before, "semi_join": restricted, "plates_found": len(found),
                          "plates_kept": len(plates), "rows_shipped": len(found),
                          "examined": st.get("rows_examined"),
                          "ms": round((time.perf_counter() - started) * 1000, 1)})
            if not plates:
                break
        trace += [dict(s, round=0) for s in steps]
        return sorted(plates or []), steps

    @staticmethod
    def _boost_partials(store: Dict, new_keys: Dict) -> None:
        """A plate that fits a witness's partial number is a lead: carry it on at full strength."""
        from .integrate import partial_patterns
        pats = []
        for item in store.values():
            if item["table"] == "fir_vehicle" and "partly seen" in str(item["data"].get("vehicle_desc") or ""):
                pats += partial_patterns(item["data"]["vehicle_desc"])
        if not pats:
            return
        for item in store.values():
            if item["table"] != "anpr_read":
                continue
            mark = plate_text.normalise(item["data"].get("observed_mark") or "")
            if mark and any(p["regex"].match(mark) for p in pats):
                new_keys.setdefault("plate", {})[mark] = max(new_keys.get("plate", {}).get(mark, 0), 0.8)

    @staticmethod
    def event_anchors(store: Dict, sent: set) -> List[Dict]:
        """Context found through an event's time and place rather than a key.

        A hit-and-run FIR names no offending vehicle, only a partial number
        and where it happened. The cameras that saw the road in the next 90
        minutes are the place to look, so the camera node gets a sub-query for
        reads at that gantry in that window; the partial number is matched
        against what comes back (integrate.findings)."""
        out = []
        for item in list(store.values()):
            if item["node"] != "police" or item["table"] != "fir_vehicle":
                continue
            d = item["data"]
            if "partly seen" not in str(d.get("vehicle_desc") or ""):
                continue
            key = ("camera", "event", d.get("fir_no"))
            if key in sent:
                continue
            fir = next((x["data"] for x in store.values() if x["table"] == "fir" and x["data"].get("fir_no") == d.get("fir_no")), None)
            if not fir:
                continue
            place = str(fir.get("occurrence_place") or "")
            gantry = next((g for g in L.GANTRY_META if g in place), None)
            if not gantry:
                continue
            sent.add(key)
            from datetime import datetime, timedelta
            t0 = datetime.fromisoformat(str(fir["occurred_at"])[:19])
            out.append({"type": "filter", "table": "anpr_read", "where": [["gantry_location", "=", gantry]],
                        "since": t0.strftime("%Y-%m-%d %H:%M:%S"),
                        "until": (t0 + timedelta(minutes=90)).strftime("%Y-%m-%d %H:%M:%S"),
                        "weight": round(0.75 * item["score"], 3),
                        "label": f"reads at {gantry} in the 90 min after {d.get('fir_no')} (hit and run)"})
        return out

    @staticmethod
    def _selected_plates(node: str, res: Dict) -> set:
        """Plates of the rows nearest the condition: the anchor rows themselves, or for a
        table without a plate (an FIR, a claim) the first rows the walk reached that have one."""
        cols = {t: c for t, c in KEYMAP.get(node, {}).get("plate", [])}
        by_hop: Dict[int, set] = {}
        for row in res.get("rows", []):
            c = cols.get(row["table"])
            if not c:
                continue
            v = plate_text.normalise(row["data"].get(c) or "")
            if v and any(ch.isdigit() for ch in v):
                by_hop.setdefault(row["hop"], set()).add(v)
        return by_hop[min(by_hop)] if by_hop else set()

    # ---- Part B: reads and records the noisy matcher ties to a plate ----
    def partb_anchors(self, plates: List[str]) -> Dict[str, List[Dict]]:
        extra: Dict[str, List[Dict]] = {}
        if not self.partb or not getattr(self.partb, "ready", False):
            return extra
        if getattr(self.partb, "warming", False):
            # Part B is resolving every camera read once, after start-up, and holds
            # its engine until it is done; a question asked meanwhile is answered
            # without these extra anchors rather than made to wait for it.
            return extra
        try:
            for plate in plates[:4]:
                reads = [r for r in self.partb.engine.reads_for_vehicle(plate, min_p=0.5) if not r["exact"]]
                if reads:
                    extra.setdefault("camera", []).append(
                        {"type": "read", "values": [r["read_id"] for r in reads],
                         "weight": round(max(r["probability"] for r in reads), 3),
                         "label": f"Part B matcher: reads of {plate} recorded under another plate"})
                recs = [r for r in self.partb.engine.records_for_vehicle(plate) if r["probability"] < 1.0 or
                        plate_text.normalise(r["recorded"]) != plate]
                for r in recs:
                    if r["source"] == "insurance":
                        extra.setdefault("insurance", []).append(
                            {"type": "policy", "values": [r["key"]], "weight": round(r["probability"], 3),
                             "label": f"Part B: policy {r['key']} recorded as {r['recorded']}"})
                    elif r["source"] == "police":
                        extra.setdefault("police", []).append(
                            {"type": "plate", "values": [r["recorded"]], "weight": round(r["probability"], 3),
                             "label": f"Part B: police record written {r['recorded']}"})
        except Exception:                                           # noqa: BLE001
            pass
        return extra

    # ---- the rounds ----
    def run(self, seed: Dict, max_rounds: Optional[int] = None) -> Dict:
        qid = uuid.uuid4().hex[:10]
        started = time.perf_counter()
        trace: List[Dict] = []
        selection = None
        keys: Dict[str, Dict[str, float]] = {}
        for k, vals in (seed.get("keys") or {}).items():
            keys[k] = {v: 1.0 for v in vals}
        if not keys:
            plates, steps = self.select(seed, qid, trace)
            matched = len(plates)
            if len(plates) > self.MAX_SEED_VEHICLES:
                plates = plates[:self.MAX_SEED_VEHICLES]
            selection = {"steps": steps, "matched": matched, "kept": len(plates)}
            if plates:
                keys["plate"] = {p: 1.0 for p in plates}
        store: Dict[Tuple[str, str, str], Dict] = {}
        sent = set()
        extra = self.partb_anchors(sorted(keys.get("plate", {})))
        rounds = []
        pending = keys
        origin_all: Dict[Tuple[str, str], set] = {}
        event_next: Dict[str, List[Dict]] = {}
        for r in range(1, (max_rounds or self.MAX_ROUNDS) + 1):
            per_node: Dict[str, List[Dict]] = {}
            for ktype, vals in pending.items():
                route_type = ktype
                for node in NODES:
                    km = KEYMAP.get(node, {})
                    t = ktype if ktype in km else ("fir_ref" if ktype == "fir" and "fir_ref" in km else None)
                    if not t:
                        continue
                    fresh = {v: w for v, w in vals.items() if (node, t, v) not in sent and not
                             (r > 1 and ktype not in ("person", "phone", "email")
                              and node in origin_all.get((ktype, v), ()))}
                    if not fresh:
                        continue
                    for v in fresh:
                        sent.add((node, t, v))
                    by_w = sorted(fresh.items(), key=lambda x: -x[1])[:PER_TYPE.get(route_type, 10)]
                    weight = max(w for _, w in by_w)
                    a = {"type": t, "values": [v for v, _ in by_w], "weight": round(weight, 3),
                         "label": f"{'your' if r == 1 else 'round ' + str(r - 1)} {ktype} keys"}
                    if t == "person":
                        a["threshold"] = 0.88
                    per_node.setdefault(node, []).append(a)
            if r == 1:
                for node, anchors in extra.items():
                    per_node.setdefault(node, []).extend(anchors)
            for node, anchors in event_next.items():
                per_node.setdefault(node, []).extend(anchors)
            event_next = {}
            if not per_node:
                break
            if r > 1 and not any(a for a in per_node.values()):
                break
            reqs = {n: self._request(n, a, seed, qid, r) for n, a in per_node.items()}
            responses = self._context_calls(reqs, r, qid, trace)
            new_keys: Dict[str, Dict[str, float]] = {}
            origin: Dict[Tuple[str, str], set] = {}
            hop_of = {}
            for node, res in responses.items():
                for row in res.get("rows", []):
                    key = (node, row["table"], row["pk"])
                    hop_of[(node, f'{row["table"]}:{row["pk"]}')] = row["hop"]
                    if key not in store or store[key]["score"] < row["score"]:
                        store[key] = {"node": node, "table": row["table"], "pk": row["pk"], "score": row["score"],
                                      "hop": row["hop"], "round": r, "via": row["via"], "parent": row["parent"],
                                      "role": row.get("role"), "data": row["data"]}
                for ktype, items in (res.get("keys") or {}).items():
                    for k in items:
                        value, score = k["value"], k["score"]
                        if ktype == "fir_ref":
                            fir = rdr.standardise_fir_ref(value).get("fir")
                            if not fir:
                                continue
                            ktype2, value = "fir", fir
                        else:
                            ktype2 = ktype
                        if ktype2 == "plate" and node == "camera":
                            value = plate_text.normalise(value) or value
                        w = score * KEY_WEIGHT.get(ktype2, 0.6) * ROUND_DECAY
                        if ktype2 in ("person", "phone", "email") and score < 0.35:
                            continue
                        if w < KEY_MIN:
                            continue
                        new_keys.setdefault(ktype2, {})
                        new_keys[ktype2][value] = max(new_keys[ktype2].get(value, 0.0), round(w, 4))
                        origin.setdefault((ktype2, value), set()).add(node)
            self._boost_partials(store, new_keys)
            rounds.append({"round": r, "nodes": sorted(per_node), "anchors": sum(len(a) for a in per_node.values()),
                           "rows_merged": len(store),
                           "new_keys": {k: len(v) for k, v in new_keys.items()}})
            pending = new_keys
            origin_all = origin
            for anchor in self.event_anchors(store, sent):
                event_next.setdefault("camera", []).append(anchor)
            if event_next and not pending:
                pending = {}
        shipped = sum(e.get("rows_returned") or 0 for e in trace if e.get("round", 0) >= 1)
        held = max([e.get("table_rows") or 0 for e in trace] + [0])
        return {"query_id": qid, "seed_keys": {k: sorted(v) for k, v in keys.items()}, "selection": selection,
                "store": store, "trace": trace, "rounds": rounds,
                "stats": {"ms": round((time.perf_counter() - started) * 1000, 1), "rows_shipped": shipped,
                          "rows_in_context": len(store), "calls": len(trace),
                          "rows_held_by_nodes": self._held(trace)}}

    @staticmethod
    def _held(trace):
        by_node = {}
        for e in trace:
            if e.get("table_rows"):
                by_node[e["node"]] = e["table_rows"]
        return {"by_node": by_node, "total": sum(by_node.values())}
