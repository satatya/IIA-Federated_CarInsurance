"""
Phase 3 on the mediator's API: /api/v3/...

    GET  /api/v3/status            the six nodes: where, reachable, tables, Phase 3 capability
    GET  /api/v3/examples          example questions
    GET  /api/v3/parse?q=...       how the RDR rules read a question (no federation)
    POST /api/v3/ask               {"question": ...}  or  {"form": {...}}  -> the integrated answer
    GET  /api/v3/graph/{node}      one node's tables and FK-PK edges (discovered by the node)
    GET  /api/v3/doc/{node}/{id}   a document's text; /file for the original (proxied, never stored)
    GET  /api/v3/rdr               the rule trees;  POST /api/v3/rdr/rule  add a rule (with its case)
    GET  /api/v3/evaluation        the measured evaluation (evaluate.py)
"""
from __future__ import annotations

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from . import documents, integrate, nlq, rdr
from .expand import reference_date
from .federation import NODES, Federator, LocalNodes, Phase3Nodes
from .schema import KEYMAP

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVAL_FILE = os.path.join(HERE, "phase3", "evaluation.json")


class Phase3:
    def __init__(self, here: str = HERE, partb: Callable[[], Any] = lambda: None):
        self.here = here
        self.partb = partb
        self.ref = reference_date(here)
        self.local = LocalNodes(here)
        self.nodes = Phase3Nodes(self.local)
        self.fed = Federator(self.nodes, self.ref)
        self.pool = ThreadPoolExecutor(8)
        self.lock = threading.Lock()
        self.last: Dict[str, Any] = {}

    def start(self, one_at_a_time: bool = False):
        self.nodes.start_local(one_at_a_time)

    def stop(self):
        self.local.stop()

    # ------------------------------------------------------------------
    def ask(self, question: Optional[str] = None, form: Optional[Dict] = None, rounds: Optional[int] = None,
            docs: bool = True) -> Dict:
        seed = nlq.parse(question, self.ref) if question else nlq.seed_from_form(form or {}, self.ref)
        if seed.get("empty"):
            return {"seed": seed, "ok": False,
                    "error": "Nothing to search on: give a plate, a name, an FIR / challan / claim number, "
                             "or say what happened (stolen, accident, challan ...)."}
        pb = self.partb()
        self.fed.partb = pb
        ctx = self.fed.run(seed, rounds)
        answer = integrate.assemble(ctx["store"], self.ref, pb)
        relation = apply_relations(seed, ctx, answer)
        doc_part = documents.run(self.nodes, self.pool, answer, ctx["store"], seed) if docs and ctx["store"] else None
        rows = sorted(ctx["store"].values(), key=lambda r: -r["score"])
        out = {
            "ok": True, "query_id": ctx["query_id"], "reference_date": self.ref.isoformat(), "seed": seed,
            "seed_keys": ctx["seed_keys"], "selection": ctx["selection"], "relation": relation,
            "trace": ctx["trace"], "rounds": ctx["rounds"], "stats": ctx["stats"],
            "summary": summarise(seed, ctx, answer, relation, doc_part),
            "rows": [{k: r[k] for k in ("node", "table", "pk", "score", "hop", "round", "via", "role", "data")}
                     for r in rows[:400]],
            **answer, "documents": doc_part,
        }
        with self.lock:
            self.last = {"query_id": ctx["query_id"]}
        return out


def apply_relations(seed: Dict, ctx: Dict, answer: Dict) -> Optional[Dict]:
    """'... seen after the theft': a condition across two sources, checked on the joined context."""
    rels = seed.get("relations") or []
    if not rels:
        return None
    seeds = set(ctx["seed_keys"].get("plate", []))
    out = {}
    for rel in rels:
        if rel in ("after_theft", "after_recovery"):
            kinds = {"seen_after_theft", "challan_after_theft", "claim_settled_vehicle_seen"}
            if "sighting" in seed.get("intents", []) and "challan" not in seed.get("intents", []):
                kinds = {"seen_after_theft", "claim_settled_vehicle_seen"}
            hit = sorted({f["plate"] for f in answer["findings"] if f["kind"] in kinds and f["plate"]})
            if seeds:
                hit = [p for p in hit if p in seeds]
            out[rel] = {"satisfied_by": hit, "of": len(seeds)}
            keep = set(hit)
            if keep:
                for v in answer["vehicles"]:
                    v["satisfies"] = v["plate"] in keep
    return out


def summarise(seed: Dict, ctx: Dict, answer: Dict, relation: Optional[Dict], docs: Optional[Dict]) -> List[str]:
    lines = []
    sel = ctx.get("selection")
    if sel:
        lines.append(f"{sel['matched']} vehicle(s) met the conditions"
                     + (f"; the context below follows the first {sel['kept']}" if sel["kept"] < sel["matched"] else "")
                     + ".")
    if relation:
        for rel, r in relation.items():
            lines.append(f"{len(r['satisfied_by'])} of {r['of']} {rel.replace('_', ' ')}: "
                         f"{', '.join(r['satisfied_by'][:6]) or 'none'}.")
    st = ctx["stats"]
    lines.append(f"{len(ctx['rounds'])} round(s), {st['calls']} sub-queries to the nodes; "
                 f"{st['rows_shipped']} rows shipped out of {st['rows_held_by_nodes']['total']:,} held "
                 f"({st['rows_in_context']} distinct rows of context).")
    alerts = [f for f in answer["findings"] if f["severity"] == "alert"]
    for f in alerts[:4]:
        lines.append(f["text"])
    if docs:
        lines.append(f"{docs['stats']['integrated']} document(s) verified against the context, from "
                     f"{docs['stats']['candidates']} candidates the nodes ranked.")
    return lines


# ======================================================================
# Routes
# ======================================================================
class AskBody(BaseModel):
    question: Optional[str] = None
    form: Optional[Dict[str, Any]] = None
    rounds: Optional[int] = None
    documents: bool = True


class RuleBody(BaseModel):
    tree: str
    at: str
    branch: str
    tests: List[List[Any]]
    then: str
    because: str


def make_router(service_getter: Callable[[], Optional[Phase3]]) -> APIRouter:
    r = APIRouter(prefix="/api/v3", tags=["Phase 3"])

    def svc() -> Phase3:
        s = service_getter()
        if s is None:
            raise HTTPException(status_code=503, detail="Phase 3 is not running")
        return s

    @r.get("/status")
    def status():
        s = svc()
        return {"reference_date": s.ref.isoformat(), "nodes": s.nodes.status(), "keymap": KEYMAP}

    @r.get("/examples")
    def examples():
        from . import examples as ex
        return {"examples": ex.load()}

    @r.get("/parse")
    def parse(q: str):
        return nlq.parse(q, svc().ref)

    @r.post("/ask")
    def ask(body: AskBody):
        if not body.question and not body.form:
            raise HTTPException(status_code=400, detail="give a question or a form")
        return svc().ask(body.question, body.form, body.rounds, body.documents)

    @r.get("/graph/{node}")
    def graph(node: str):
        if node not in NODES:
            raise HTTPException(status_code=404, detail="no such node")
        s = svc()
        try:
            g = s.nodes.call(node, "GET", "/graph", timeout=(4, 15))
        except Exception as exc:                                    # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc))
        import context_engine
        out_deg = {}
        for e in g.get("edges", []):
            out_deg[e["from"]] = out_deg.get(e["from"], 0) + 1
        keyed = {t for cols in KEYMAP.get(node, {}).values() for t, _ in cols}
        roles = {}
        for t, spec in g.get("tables", {}).items():
            if out_deg.get(t, 0) >= 2:
                roles[t] = "link"
            elif not out_deg.get(t) and not spec.get("time_columns") and t not in keyed:
                roles[t] = "lookup"
            else:
                roles[t] = "entity"
        g["roles"] = roles
        g["keymap"] = KEYMAP.get(node, {})
        return g

    @r.get("/doc/{node}/{doc_id}")
    def doc(node: str, doc_id: str):
        if node not in NODES:
            raise HTTPException(status_code=404, detail="no such node")
        d = documents.fetch_text(svc().nodes, node, doc_id)
        if not d:
            raise HTTPException(status_code=404, detail="no such document")
        return d

    @r.get("/doc/{node}/{doc_id}/file")
    def doc_file(node: str, doc_id: str):
        if node not in NODES:
            raise HTTPException(status_code=404, detail="no such node")
        s = svc()
        c = s.nodes.client(node)
        if c is None:
            raise HTTPException(status_code=502, detail="node unavailable")
        resp = c._session.get(f"{c.base_url}/doc/{doc_id}/file", timeout=(4, 20))
        if resp.status_code != 200:
            raise HTTPException(status_code=resp.status_code, detail="file unavailable")
        return Response(content=resp.content, media_type=resp.headers.get("content-type", "application/octet-stream"))

    @r.get("/rdr")
    def rules():
        return {name: {"description": t.description, "rules": t.rules()} for name, t in rdr.RULES.trees.items()}

    @r.post("/rdr/rule")
    def add_rule(body: RuleBody):
        if body.tree not in rdr.RULES.trees:
            raise HTTPException(status_code=400, detail="no such tree")
        try:
            rule = rdr.RULES.add(body.tree, body.at, body.branch, body.tests, body.then, body.because)
        except Exception as exc:                                    # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc))
        return {"added": rule}

    @r.get("/evaluation")
    def evaluation():
        if not os.path.exists(EVAL_FILE):
            raise HTTPException(status_code=404, detail="run  python -m phase3.evaluate  first")
        with open(EVAL_FILE) as fh:
            return json.load(fh)

    return r
