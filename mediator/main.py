"""
FastAPI application — Ministry of Transportation integration API
================================================================
Exposes the GAV mediator over HTTP.

    GET    /api/v1/vehicle/{plate}          global view for one plate
    GET    /api/v1/vehicles                 paginated assessment of all vehicles
    GET    /api/v1/vehicles/flagged         non-compliant vehicles only
    GET    /api/v1/unresolved               reads the system cannot attribute
    GET    /api/v1/schema-mapping           the discovered attribute mapping
    GET    /api/v1/link-index               identity resolution statistics
    GET    /api/v1/rules                    the declared conflict-resolution rules
    GET    /api/v1/reports                  the Ministry's report log
    POST   /api/v1/vehicle/{plate}/report   file one finding
    POST   /api/v1/sweep                    assess and report in bulk
    POST   /api/v1/vehicle                  register a vehicle across sources
    PUT    /api/v1/vehicle/{plate}          amend a vehicle
    DELETE /api/v1/vehicle/{plate}          remove a vehicle from all sources
    GET    /health

Part B (approximate matching and cleansing under noise):

    GET    /api/v2/status                     matcher, versions, last change
    POST   /api/v2/match/plate                noisy plate -> ranked vehicles
    POST   /api/v2/match/image                image -> OCR passes -> ranked vehicles
    GET    /api/v2/match/vehicle/{p}/reads    vehicle -> reads that may show it
    GET    /api/v2/match/vehicle/{p}/records  vehicle -> agency records naming it
    GET    /api/v2/quality/scan               every anomaly, with repair and evidence
    POST   /api/v2/quality/apply              apply automatic fixes
    POST   /api/v2/quality/review/{id}        a person's decision
    GET    /api/v2/quality/log                audit log;  POST .../undo/{change}
    GET|POST|PUT|DELETE /api/v2/camera/read*  live camera reads
    GET    /api/v2/eval, /api/v2/vibe         evidence for the evaluation

The write endpoints apply a compensating rollback: if any source rejects the
write, rows already committed elsewhere are deleted again, and the response
reports what happened per source. SQLite gives no cross-database transaction,
so atomicity has to be built rather than claimed.
"""

import functools
import json
import os
import threading
import time
from dotenv import load_dotenv
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional, Dict
from sqlalchemy import text

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import requests
from pydantic import BaseModel, Field

HERE = os.path.dirname(os.path.abspath(__file__))
# .env before the project modules: the node client reads its settings
# (NODE_READ_TIMEOUT, NODE_BREAKER_THRESHOLD ...) when it is imported.
load_dotenv(os.path.join(HERE, ".env"))

import plate as plate_util                                         # noqa: E402
from mediator import RULES, GAVMediator                            # noqa: E402
from schema_matcher import generate_mapping                        # noqa: E402

STATIC_DIR = os.path.join(HERE, "static")
FRAMES_DIR = os.path.join(HERE, "frames")

_mapping: dict = {}
_mediator: Optional[GAVMediator] = None
_partb = None                       # Part B: matcher + cleansing (partb.PartB)
_phase3 = None                      # Phase 3: pushdown, context discovery, documents (phase3.api.Phase3)


# ======================================================================
# Request bodies
# ======================================================================

# The UI was written against an earlier field vocabulary. Rather than force a
# frontend rewrite, the API accepts both and normalises to global attribute
# names — which is itself a small instance of the problem this project is
# about: two clients naming the same concept differently.
LEGACY_FIELDS = {
    "owner_name": "owner",
    "vehicle_class": "vehicle_category",
    "registration_date": "registered_on",
    "chassis_no": "chassis",
    "policy_no": "policy_id",
    "insurer_name": "insurer",
    "start_date": "cover_begins",
    "expiry_date": "cover_ends",
    "insurance_status": "declared_policy_state",
    "is_stolen": "theft_flag",
    "fir_number": "theft_case",
    "is_scrapped": "scrap_flag",
    "camera_location": "sighting_place",
    "ocr_confidence": "read_quality",
}


def normalise_fields(payload: dict) -> dict:
    """Fold legacy field names onto global attribute names."""
    out = {}
    for key, value in payload.items():
        if value is None:
            continue
        out[LEGACY_FIELDS.get(key, key)] = value
    return out


class VehicleCreate(BaseModel):
    model_config = {"extra": "allow"}

    plate: str
    targets: Dict[str, bool] = Field(default_factory=lambda: {"rto": True, "insurance": True, "police": True, "camera": True})
    owner: Optional[str] = None
    vehicle_category: Optional[str] = None
    registered_on: Optional[str] = None
    chassis: Optional[str] = None
    propulsion: Optional[str] = None
    policy_id: Optional[str] = None
    insurer: Optional[str] = None
    cover_begins: Optional[str] = None
    cover_ends: Optional[str] = None
    declared_policy_state: Optional[str] = None
    cover_type: Optional[str] = None
    theft_flag: Optional[bool] = None
    theft_case: Optional[str] = None
    scrap_flag: Optional[bool] = None
    sighting_place: Optional[str] = None
    read_quality: Optional[float] = None


class VehicleUpdate(BaseModel):
    model_config = {"extra": "allow"}

    owner: Optional[str] = None
    vehicle_category: Optional[str] = None
    chassis: Optional[str] = None
    propulsion: Optional[str] = None
    insurer: Optional[str] = None
    cover_begins: Optional[str] = None
    cover_ends: Optional[str] = None
    declared_policy_state: Optional[str] = None
    theft_flag: Optional[bool] = None
    theft_case: Optional[str] = None
    scrap_flag: Optional[bool] = None

class SQLRequest(BaseModel):
    query: str
    target: str


# Which global attributes each source is allowed to be given on a write.
WRITE_SCOPE = {
    "rto": ["owner", "vehicle_category", "registered_on", "chassis", "propulsion"],
    "insurance": ["policy_id", "insurer", "cover_begins", "cover_ends",
                  "declared_policy_state", "cover_type"],
    "police": ["theft_flag", "theft_case", "scrap_flag"],
    "camera": ["sighting_place", "read_quality", "sighting_time"],
}


# ======================================================================
# Lifespan
# ======================================================================

def _start_partb():
    """Load the trained matcher and the cleansing engine; warm them up in the background."""
    global _partb
    try:
        from partb import PartB
        _partb = PartB(_mapping, HERE, on_change=_on_source_change)
        _partb.foreground = lambda: _FOREGROUND["n"]
        if _partb.ready:
            print(f"\nPart B matcher loaded ({_partb.service.describe()['ocr_channel_trained_on']} OCR "
                  f"readings learned); resolving every camera read in the background")
            _partb.warm_up()
        else:
            print(f"\nPart B matcher not loaded: {_partb.error}")
    except Exception as exc:                                       # noqa: BLE001
        _partb = None
        print(f"\nPart B unavailable: {type(exc).__name__}: {exc}")


def _start_phase3():
    """Start the node processes this laptop runs (camera, MoT, web, and any agency
    .env names no URL for); the teammates' nodes are reached at their URLs."""
    global _phase3
    try:
        from phase3.api import Phase3
        _phase3 = Phase3(HERE, partb=lambda: _partb)
        threading.Thread(target=_start_phase3_nodes, name="phase3-nodes", daemon=True).start()
        remote = [n for n in ("rto", "insurance", "police") if _phase3.nodes.is_remote(n)]
        print(f"\nPhase 3 ready: pushdown to {', '.join(remote) or 'no remote nodes'}"
              f"{' (remote)' if remote else ''}; local node processes start once Part B's warm-up is done")
    except Exception as exc:                                       # noqa: BLE001
        _phase3 = None
        print(f"\nPhase 3 unavailable: {type(exc).__name__}: {exc}")


def _start_phase3_nodes():
    """This laptop's node processes, one at a time, after Part B's warm-up.

    Started all at once, at start-up, five Python processes competed with the
    warm-up for the processor and slowed the first Dashboard load. A Phase 3
    page used before they are up starts the node it needs on demand."""
    deadline = time.monotonic() + 120
    while _partb is not None and getattr(_partb, "warming", False) and time.monotonic() < deadline:
        time.sleep(0.5)
    if _phase3 is not None:
        _phase3.start(one_at_a_time=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _mapping, _mediator
    print("\nStarting the MoT integration API")
    print("\nDiscovering source schemas")
    _mapping = generate_mapping(db_dir=HERE, verbose=True)
    _mediator = GAVMediator(_mapping, db_dir=HERE)
    totals = _mediator.link_index.stats.get("_totals", {})
    print(f"\nLinkage index built: {totals.get('canonical_marks')} canonical marks, "
          f"{totals.get('known_marks')} known, {totals.get('orphan_marks')} unattributable")
    _start_partb()
    _start_phase3()
    print("\nReady on http://127.0.0.1:8000  (docs at /docs)\n")
    yield
    if _phase3 is not None:
        _phase3.stop()
    if _mediator:
        _mediator.close()
    print("\nShut down")


app = FastAPI(
    title="MoT vehicle integration API",
    description="A Global-As-View mediator over five autonomous vehicle data "
                "sources, producing defensible compliance findings.",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])

# Requests someone is waiting on that never wait for Part B's start-up warm-up:
# Part A, Phase 3, and Part B's plate matching and status. The warm-up steps
# aside while there are any (PartB.warm_up). Part B's cleansing and reverse
# lookups are not counted: they wait for the warm-up to finish, and slowing it
# for them would only make them wait longer.
_FOREGROUND = {"n": 0}
_FOREGROUND_V2 = ("/api/v2/status", "/api/v2/catalog", "/api/v2/match/plate", "/api/v2/match/image")


@app.middleware("http")
async def _count_foreground(request, call_next):
    path = request.url.path
    fg = path.startswith("/api/v1/") or path.startswith("/api/v3/") or path in _FOREGROUND_V2
    if fg:
        _FOREGROUND["n"] += 1
    try:
        return await call_next(request)
    finally:
        if fg:
            _FOREGROUND["n"] -= 1

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
from phase3.api import make_router as _phase3_router                        # noqa: E402
app.include_router(_phase3_router(lambda: _phase3))
os.makedirs(FRAMES_DIR, exist_ok=True)
app.mount("/frames", StaticFiles(directory=FRAMES_DIR), name="frames")


# Handlers are plain functions, so FastAPI runs each in a worker thread and a
# slow tunnel never freezes the server. Work that queries or rebuilds the
# mediator takes this lock, because the batch prefetch cache is shared. Status
# endpoints (federation, health, schema mapping) do not, so the Federation tab
# answers even while a large page is still being fetched over a tunnel.
_WORK = threading.RLock()


def _serialised(fn):
    @functools.wraps(fn)
    def inner(*args, **kwargs):
        with _WORK:
            return fn(*args, **kwargs)
    return inner


def _require_mediator():
    if _mediator is None:
        raise HTTPException(status_code=503, detail="Mediator not initialised")
    _fresh()
    return _mediator


def _on_source_change(sources):
    """A source's data changed (an insert, delete or edit, here or on a node): re-link."""
    if _mediator is None:
        return
    with _WORK:
        _rebuild_index(_mediator)
    print(f"  data changed in {', '.join(sources)}: linkage index rebuilt")


def _fresh():
    """Notice inserts, deletes and edits made anywhere, before answering (throttled).

    Not while Part B's start-up warm-up runs: it is reading every source at that
    moment anyway, and the check would wait for the warm-up's whole scan (about
    20 s), holding the first Dashboard load for all of it."""
    if _partb is not None and _partb.ready and not _partb.warming:
        try:
            _partb.ensure_fresh()
        except Exception as exc:                                   # noqa: BLE001
            print(f"  freshness check failed: {exc}")


def _require_partb():
    if _partb is None or not _partb.ready:
        raise HTTPException(status_code=503, detail=(_partb.error if _partb else None) or
                            "Part B matcher not loaded: run  python -m matching.train  in the mediator folder")
    return _partb


# ======================================================================
# Read endpoints
# ======================================================================

@app.get("/", include_in_schema=False)
async def root():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))

@app.post("/api/v1/sync")
@_serialised
def sync():
    """Re-read node URLs, rediscover schemas and rebuild the linkage index.

    Use this after a teammate restarts a node on a new tunnel URL: edit .env,
    then sync, instead of restarting the mediator.
    """
    global _mapping, _mediator
    import node_client
    load_dotenv(os.path.join(HERE, ".env"), override=True)
    node_client.reset_clients()
    _mapping = generate_mapping(db_dir=HERE, verbose=True)
    _mediator = GAVMediator(_mapping, db_dir=HERE)
    _start_partb()
    totals = _mediator.link_index.stats.get("_totals", {})
    return {"status": "success", "linkage": totals,
            "federation": _mediator.federation_status()}

@app.post("/api/v1/seed")
def seed_network():
    """Retired.

    This used to push a handful of rows into each node with string-built SQL,
    inventing its own table names. That is how the nodes ended up holding a few
    stub rows under columns that did not match the shared schema. Source data
    now comes from one seeded build, distributed as whole database files, so
    every node provably holds data from the same run.
    """
    raise HTTPException(
        status_code=410,
        detail="Seeding from the mediator was removed. Build the cluster with "
               "`python cluster_build.py`, then give each node the database "
               "and manifest from its bundle in dist/.")


@app.get("/api/v1/federation")
def federation():
    """Where each source lives, whether it answers, and how fast.

    This is the federation evidence for the demo: it names the machine each
    agency's data sits on and shows the cost of reaching it.
    """
    mediator = _require_mediator()
    sources = mediator.federation_status()
    builds = {s.get("build_id") for s in sources if s.get("build_id")}
    local_build = None
    manifest_path = os.path.join(HERE, "manifest.json")
    if os.path.exists(manifest_path):
        try:
            with open(manifest_path) as fh:
                local_build = json.load(fh).get("build_id")
        except Exception:                                   # noqa: BLE001
            local_build = None
    if local_build:
        builds.add(local_build)
    return {
        "sources": sources,
        "remote_count": sum(1 for s in sources if s["placement"] == "remote"),
        "local_count": sum(1 for s in sources if s["placement"] == "local"),
        "unreachable": [s["source"] for s in sources if not s.get("reachable")],
        "local_build_id": local_build,
        # Every node should carry the same build id. More than one means some
        # laptop is running data from a different generation run, and the
        # cross-source joins will quietly under-report.
        "build_consistent": len(builds) <= 1,
        "build_ids": sorted(b for b in builds if b),
    }


@app.get("/api/v1/network_logs")
def network_logs():
    """Recent log lines from each remote node, for the demo."""
    import node_client
    logs = {}
    for source, client in node_client.all_clients().items():
        try:
            data = client._call("GET", "/logs")
            logs[source] = data.get("logs", [])
        except Exception as exc:                            # noqa: BLE001
            logs[source] = [f"node unreachable: {exc}"]
    return logs


@app.get("/health")
def health():
    totals = _mediator.link_index.stats.get("_totals", {}) if _mediator else {}
    return {
        "status": "healthy" if _mediator else "starting",
        "matcher_mode": _mapping.get("mode"),
        "semantic_available": _mapping.get("semantic_available"),
        "sources": list((_mapping.get("sources") or {}).keys()),
        "linkage": totals,
    }


@app.get("/api/v1/vehicle/{plate}")
@_serialised
def vehicle(plate: str, as_of: Optional[str] = Query(
        None, description="ISO date to assess against. Defaults to the most "
                          "recent sighting.")):
    """
    The global view for one plate.

    Never 404s on an unrecognised plate: a plate the system cannot attribute is
    a finding in its own right, returned as INSUFFICIENT_EVIDENCE with reasons.
    """
    mediator = _require_mediator()
    view = mediator.query_vehicle(plate, as_of=as_of)
    if _partb is not None and _partb.ready:
        mark = view.get("canonical_mark")
        known = (view.get("identity") or {}).get("known")
        # Part B: reads filed under a misread string that the matcher attributes here
        view["probable_sightings"] = _partb.probable_sightings(mark) if mark else []
        if not known:
            # a plate no register holds: which registered vehicles might it be?
            view["did_you_mean"] = _partb.suggest(plate)
        elif not view.get("sightings") and not as_of:
            # Part A cannot assess a vehicle it never saw. Part B may have seen it under
            # a misread plate: assess at that sighting, with its probability as the
            # confidence. (Once cleansing corrects the read, the sighting is exact.)
            decided = [r for r in view["probable_sightings"] if r.get("decision") == "AUTO" and r.get("best") == mark]
            if decided:
                best = max(decided, key=lambda r: r["time"] or "")
                again = mediator.query_vehicle(mark, as_of=best["time"])
                a = again["assessment"]
                if a.get("outcome") != "INSUFFICIENT_EVIDENCE" or a.get("assessed_at"):
                    a["confidence"] = round(float(best["probability"]) * float(a.get("confidence") or 1.0), 4)
                    a["confidence_basis"] = (f"assessed at a sighting the Part B matcher attributes to this vehicle: "
                                             f"read {best['read_id']} recorded '{best['recorded']}', "
                                             f"P(this vehicle) = {best['probability']:.2f}")
                    a["assessment_basis"] = "most recent probable sighting (Part B)"
                    view["assessment"] = a
                    view["assessed_with_probable_sighting"] = best
                    view["flags"] = a.get("findings") or ([a["outcome"]] if a["outcome"] != "COMPLIANT" else [])
    return view


@app.get("/api/v1/vehicles")
@_serialised
def vehicles(limit: int = Query(100, ge=1, le=1000),
                   offset: int = Query(0, ge=0),
                   outcome: Optional[str] = Query(
                       None, description="COMPLIANT | UNINSURED | SUSPICIOUS | "
                                         "INSUFFICIENT_EVIDENCE")):
    mediator = _require_mediator()
    return mediator.assess_all(limit=limit, offset=offset, outcome=outcome)


@app.get("/api/v1/vehicles/flagged")
@_serialised
def flagged(limit: int = Query(200, ge=1, le=1000),
                  offset: int = Query(0, ge=0)):
    """Vehicles whose assessment is anything other than compliant."""
    mediator = _require_mediator()
    page = mediator.assess_all(limit=limit, offset=offset)
    rows = [v for v in page["vehicles"] if v["outcome"] != "COMPLIANT"]
    summary = {}
    for row in rows:
        summary[row["outcome"]] = summary.get(row["outcome"], 0) + 1
    return {
        "total_known": page["total_known"],
        "total_flagged": len(rows),
        "offset": offset,
        "outcome_summary": summary,
        "adjudication_required": sum(1 for r in rows if r["requires_adjudication"]),
        "vehicles": rows,
        "federation": page.get("federation"),
    }


@app.get("/api/v1/unresolved")
@_serialised
def unresolved(limit: int = Query(100, ge=1, le=1000)):
    """
    Roadside reads that resolve to no known vehicle.

    A vehicle was on the road and the system cannot say which one. Part A
    reports these rather than guessing.
    """
    mediator = _require_mediator()
    rows = mediator.unresolved_reads()
    if _partb is not None and _partb.ready:
        for row in rows[:limit]:
            row["matcher"] = _partb.unresolved_guess(row["canonical_mark"])
    return {"total": len(rows), "returned": min(limit, len(rows)),
            "reads": rows[:limit]}


@app.get("/api/v1/schema-mapping")
def schema_mapping():
    """The attribute mapping the matcher discovered, with its scores."""
    return {
        "mode": _mapping.get("mode"),
        "semantic_available": _mapping.get("semantic_available"),
        "semantic_unavailable_reason": _mapping.get("semantic_unavailable_reason"),
        "threshold": _mapping.get("threshold"),
        "weights": _mapping.get("weights"),
        "global_schema": _mapping.get("global_schema"),
        "sources": _mapping.get("sources"),
    }


@app.get("/api/v1/link-index")
def link_index():
    mediator = _require_mediator()
    return {
        "per_source": {k: v for k, v in mediator.link_index.stats.items()
                       if k != "_totals"},
        "totals": mediator.link_index.stats.get("_totals", {}),
        "method": "exact_canonical",
        "note": "Part A links only on exact canonical equality, so every link "
                "score is 1.0. Reads that do not canonicalise onto a known "
                "mark are left unattributed rather than guessed.",
    }


@app.get("/api/v1/rules")
def rules():
    """The declared conflict-resolution rules the mediator applies."""
    return {"rules": RULES}


@app.get("/api/v1/reports")
@_serialised
def reports(limit: int = Query(100, ge=1, le=1000)):
    mediator = _require_mediator()
    rows = mediator.reports(limit=limit)
    return {"total_returned": len(rows), "reports": rows}


@app.get("/api/v1/canonicalise/{plate}")
def canonicalise(plate: str):
    """Show what canonicalisation does to a raw plate string."""
    mediator = _require_mediator()
    mark = plate_util.canonical(plate)
    return {
        "input": plate,
        "canonical_mark": mark,
        "wellformed": plate_util.is_wellformed(mark),
        "confusable_key": plate_util.confusable_key(mark),
        "resolution": mediator.link_index.resolve(plate),
    }


# ======================================================================
# Report endpoints
# ======================================================================

@app.post("/api/v1/vehicle/{plate}/report")
@_serialised
def file_one(plate: str, as_of: Optional[str] = None):
    """File a finding with the Ministry for one vehicle."""
    mediator = _require_mediator()
    view = mediator.query_vehicle(plate, as_of=as_of)
    result = mediator.file_report(view)
    return {"plate": plate, "canonical_mark": view["canonical_mark"],
            "assessment": view["assessment"], "filing": result}


@app.post("/api/v1/sweep")
@_serialised
def sweep(limit: Optional[int] = Query(
        None, ge=1, le=2000, description="Cap the number of vehicles assessed.")):
    """
    Assess vehicles and report every non-compliant one to the Ministry.

    This is the operation the brief asks for: report the vehicle if it is not
    insured or if anything about it is suspect. Abstentions are filed too — a
    record that the system looked and could not tell.
    """
    mediator = _require_mediator()
    return mediator.sweep(limit=limit)


# ======================================================================
# Write endpoints, with compensating rollback
# ======================================================================

@app.post("/api/v1/vehicle")
@_serialised
def create_vehicle(body: VehicleCreate):
    mediator = _require_mediator()
    mark = plate_util.canonical(body.plate)
    if not mark:
        raise HTTPException(status_code=400, detail="Unusable plate value")
    if mark in mediator.link_index.known_marks:
        raise HTTPException(status_code=409, detail={
            "message": f"{mark} already exists in at least one register",
            "sources_holding": sorted(mediator.link_index.links[mark]),
        })

    payload = normalise_fields(body.model_dump())
    committed, results = [], {}
    for source, attributes in WRITE_SCOPE.items():
        if not body.targets.get(source, False):
            continue
        wrapper = mediator.wrappers.get(source)
        if wrapper is None:
            continue
        values = {a: payload.get(a) for a in attributes if payload.get(a) is not None}
        if source == "camera" and values and "sighting_time" not in values:
            # a sighting without a timestamp cannot be assessed against, so
            # stamp it now rather than store an unusable observation
            values["sighting_time"] = datetime.now(timezone.utc)
        if source in ("camera", "police") and not values:
            # A newly registered vehicle has not been seen yet, and has
            # nothing to report to the police. Writing an empty row to either
            # source would fabricate a record: the police register is meant to
            # hold only vehicles with something against them, and an empty
            # sighting row would assert the vehicle was observed.
            results[source] = {"ok": True, "skipped": "nothing to record"}
            continue
        outcome = wrapper.insert(mark, values)
        results[source] = outcome
        if outcome.get("ok"):
            committed.append(source)
        else:
            # compensate: undo everything already written
            rolled_back = {}
            for done in committed:
                rolled_back[done] = mediator.wrappers[done].delete(mark)
            _rebuild_index(mediator)
            raise HTTPException(status_code=409, detail={
                "message": f"Write to {source} failed; all sources rolled back.",
                "failed_source": source,
                "reason": outcome.get("reason"),
                "rolled_back": rolled_back,
                "per_source": results,
            })

    _rebuild_index(mediator)
    return {"message": f"{mark} registered across {len(committed)} source(s).",
            "canonical_mark": mark, "per_source": results,
            "view": mediator.query_vehicle(mark)}


@app.put("/api/v1/vehicle/{plate}")
@_serialised
def amend_vehicle(plate: str, body: VehicleUpdate):
    mediator = _require_mediator()
    mark = plate_util.canonical(plate)
    if not mark or mark not in mediator.link_index.known_marks:
        raise HTTPException(status_code=404, detail=f"No register holds {mark}")

    payload = normalise_fields(body.model_dump())
    if not payload:
        return {"message": "Nothing to amend.", "canonical_mark": mark}

    results = {}
    for source, attributes in WRITE_SCOPE.items():
        wrapper = mediator.wrappers.get(source)
        if wrapper is None:
            continue
        values = {a: payload[a] for a in attributes if a in payload}
        if values:
            results[source] = wrapper.update(mark, values)

    _rebuild_index(mediator)
    return {"message": f"{mark} amended.", "canonical_mark": mark,
            "fields": sorted(payload), "per_source": results,
            "view": mediator.query_vehicle(mark)}


@app.delete("/api/v1/vehicle/{plate}")
@_serialised
def remove_vehicle(plate: str):
    mediator = _require_mediator()
    mark = plate_util.canonical(plate)
    if not mark or mark not in mediator.link_index.known_marks:
        raise HTTPException(status_code=404, detail=f"No register holds {mark}")
    results = {source: wrapper.delete(mark)
               for source, wrapper in mediator.wrappers.items()
               if source != "mot"}
    _rebuild_index(mediator)
    return {"message": f"{mark} removed from all operational sources. "
                       f"Ministry findings are retained for audit.",
            "canonical_mark": mark, "per_source": results}

@app.post("/api/v1/sql")
@_serialised
def execute_sql(body: SQLRequest):
    mediator = _require_mediator()
    results = {}
    targets = list(mediator.wrappers.keys()) if body.target == "all" else [body.target]
    
    for t in targets:
        target = t
        wrapper = mediator.wrappers.get(t)
        if not wrapper:
            results[target] = {"error": f"Target database '{target}' not found"}
            continue
        node_url = os.environ.get(f"{target.upper()}_NODE_URL")
        if node_url:
            try:
                resp = requests.post(f"{node_url}/sql", json={"query": body.query}, timeout=10)
                results[target] = resp.json()
            except Exception as e:
                results[target] = {"error": f"Failed to tunnel to node: {str(e)}"}
            continue

        if not wrapper.available:
            results[target] = {"error": "database not available"}
            continue
        try:
            with wrapper.engine.connect() as conn:
                result = conn.execute(text(body.query))
                if body.query.strip().upper().startswith("SELECT"):
                    rows = [dict(row._mapping) for row in result]
                    results[target] = {"rows": rows}
                else:
                    conn.commit()
                    results[target] = {"affected": result.rowcount}
        except Exception as e:
            results[target] = {"error": str(e)}
            
    return results


# ======================================================================
# Part B: approximate matching, cleansing, live camera reads   (API v2)
# ======================================================================

class PlateQuery(BaseModel):
    text: str
    colour: Optional[str] = None
    make: Optional[str] = None
    model: Optional[str] = None
    type: Optional[str] = None
    top_n: int = 10


class ImageQuery(BaseModel):
    image_base64: str
    colour: Optional[str] = None
    make: Optional[str] = None
    model: Optional[str] = None
    type: Optional[str] = None
    top_n: int = 10


class ApplyRequest(BaseModel):
    ids: Optional[list] = None          # None: every automatic fix


class ReviewRequest(BaseModel):
    option: str
    note: Optional[str] = ""


class CameraReadIn(BaseModel):
    text: Optional[str] = None
    image_base64: Optional[str] = None
    place: Optional[str] = None
    colour: Optional[str] = None
    make: Optional[str] = None
    model: Optional[str] = None
    type: Optional[str] = None
    when: Optional[str] = None


class CameraReadEdit(BaseModel):
    model_config = {"extra": "allow"}   # global attribute names: vehicle_mark, colour, make, ...


@app.get("/api/v2/status")
def v2_status():
    """Is the matcher loaded, what does it know, and what changed last."""
    if _partb is None:
        return {"ready": False, "error": "Part B not started"}
    _fresh()
    return _partb.status()


@app.post("/api/v2/match/plate")
def v2_match_plate(q: PlateQuery):
    """Every registered vehicle a noisy plate may be, with probabilities and the evidence."""
    pb = _require_partb()
    return pb.match_plate(q.text, q.colour, q.make, q.model, q.type, q.top_n)


@app.post("/api/v2/match/image")
def v2_match_image(q: ImageQuery):
    """OCR an uploaded image (every pass), then match the readings."""
    pb = _require_partb()
    try:
        return pb.match_image(q.image_base64, q.colour, q.make, q.model, q.type, q.top_n)
    except Exception as exc:                                       # noqa: BLE001
        from matching.ocr import OCRUnavailable
        if isinstance(exc, OCRUnavailable):
            raise HTTPException(status_code=503, detail=str(exc))
        raise HTTPException(status_code=400, detail=f"could not read that image: {exc}")


@app.get("/api/v2/match/vehicle/{plate}/reads")
def v2_vehicle_reads(plate: str):
    """The other direction: every camera read that may show this vehicle."""
    return _require_partb().reads_for_vehicle(plate)


@app.get("/api/v2/match/vehicle/{plate}/records")
def v2_vehicle_records(plate: str):
    """Agency records that name this vehicle, exactly or through a typo."""
    return _require_partb().records_for_vehicle(plate)


@app.get("/api/v2/quality/scan")
def v2_quality_scan(full: bool = Query(False, description="include acknowledged issues")):
    """Every anomaly in the recorded data, with the proposed repair and its evidence."""
    pb = _require_partb()
    pb.ensure_fresh(force=True)
    report = pb.engine.scan()
    out = {k: v for k, v in report.items() if k != "acknowledged"}
    if full:
        out["acknowledged"] = report["acknowledged"]
    return out


@app.post("/api/v2/quality/apply")
def v2_quality_apply(body: ApplyRequest):
    """Apply the automatic fixes (all, or the ones named), then re-scan."""
    pb = _require_partb()
    pb.ensure_fresh(force=True)
    pb.engine.scan()
    result = pb.engine.apply(body.ids)
    pb.ensure_fresh(force=True)
    return result


@app.post("/api/v2/quality/review/{issue_id}")
def v2_quality_review(issue_id: str, body: ReviewRequest):
    """A person's choice on a review item; remembered while the evidence is unchanged."""
    pb = _require_partb()
    result = pb.engine.review(issue_id, body.option, body.note or "")
    pb.ensure_fresh(force=True)
    return result


@app.get("/api/v2/quality/log")
def v2_quality_log(limit: int = Query(200, ge=1, le=10000)):
    pb = _require_partb()
    return {"changes": pb.audit.changes(limit), "counts": pb.audit.counts()}


@app.post("/api/v2/quality/undo/{change_id}")
def v2_quality_undo(change_id: int):
    pb = _require_partb()
    result = pb.engine.undo(change_id)
    pb.ensure_fresh(force=True)
    return result


@app.get("/api/v2/camera/reads")
def v2_camera_reads(limit: int = Query(50, ge=1, le=500), q: str = ""):
    return {"reads": _require_partb().camera_reads(limit, q)}


@app.post("/api/v2/camera/read")
def v2_camera_insert(body: CameraReadIn):
    """Insert a roadside read, from an image (OCR runs) or from text."""
    pb = _require_partb()
    try:
        return pb.insert_camera_read(body.text, body.image_base64, body.place, body.colour, body.make,
                                     body.model, body.type, body.when)
    except Exception as exc:                                       # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"{type(exc).__name__}: {exc}")


@app.get("/api/v2/camera/read/{read_id}")
def v2_camera_get(read_id: str):
    row = _require_partb().camera_read(read_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"no camera read {read_id}")
    return row


@app.put("/api/v2/camera/read/{read_id}")
def v2_camera_edit(read_id: str, body: CameraReadEdit):
    return _require_partb().update_camera_read(read_id, body.model_dump())


@app.delete("/api/v2/camera/read/{read_id}")
def v2_camera_delete(read_id: str):
    return _require_partb().delete_camera_read(read_id)


@app.get("/api/v2/eval")
def v2_eval():
    """The training and cleansing evaluation reports, as written by the evaluation scripts."""
    from partb import PartB
    return PartB.evaluation()


@app.get("/api/v2/vibe")
def v2_vibe():
    """The vibe-coding record: each prompt, the generated code, and the reviewed changes."""
    from partb import PartB
    return PartB.vibe()


@app.get("/api/v2/catalog")
def v2_catalog():
    from partb import PartB
    return PartB.catalog()


def _rebuild_index(mediator):
    """
    Rebuild the linkage index after a write.

    The index is derived state over autonomous sources, so any write
    invalidates it. Rebuilding is a sub-second scan at this scale; a production
    deployment would maintain it incrementally.
    """
    from link_index import LinkIndex
    mediator.link_index = LinkIndex(mediator.mapping, mediator.db_dir)
    for wrapper in mediator.wrappers.values():
        wrapper.link_index = mediator.link_index
