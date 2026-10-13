"""
Agency node: serves ONE source database over HTTP so the mediator on another
machine can federate queries to it.

The node holds no integration logic. It answers queries against its own silo,
describes its own schema, and refuses to pretend it holds data when it does not.

Environment
  NODE_NAME      source label reported to the mediator      (default: rto)
  NODE_DB        path to this node's database               (default: <NODE_NAME>.db)
  NODE_TOKEN     shared secret; required for writes. Unset => node is read-only.
  NODE_MIN_ROWS  refuse to start below this row count       (default: 10)

Routes
  GET  /          agency dashboard (no CDN dependencies)
  GET  /health    row counts, schema fingerprint, write status
  GET  /auth      whether the X-Node-Token supplied is accepted
  GET  /schema    tables, columns, primary keys
  POST /fetch     batch key lookup: {"table","column","values":[...]}  <- the fast path
  POST /sql       {"query": ..., "params": {...}}
"""
import hashlib
import json
import logging
import os
import sqlite3
import time
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import create_engine, inspect, text

HERE = os.path.dirname(os.path.abspath(__file__))
NODE_NAME = os.environ.get("NODE_NAME", "rto").strip().lower()
DB_PATH = os.path.abspath(os.environ.get("NODE_DB") or os.path.join(HERE, f"{NODE_NAME}.db"))
TOKEN = os.environ.get("NODE_TOKEN") or None
MIN_ROWS = int(os.environ.get("NODE_MIN_ROWS", "10"))
DASHBOARD = os.path.join(HERE, "static", "dashboard.html")
MANIFEST = os.path.join(HERE, "manifest.json")

# Column names belonging to the mediator's GLOBAL schema. A local silo must use
# its own vocabulary. Finding these means the table was created by a stub rather
# than by the shared generation run -- and a node whose columns already match the
# global schema hands the schema matcher its own answer key.
GLOBAL_ONLY_NAMES = {"vehicle_mark"}

logging.basicConfig(
    filename=os.path.join(HERE, "node.log"), level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("node")


def _check_database() -> List[str]:
    """Fail loudly at startup rather than serve an empty or stub silo.

    SQLite silently creates a missing file. A live but empty node answers every
    lookup with zero rows, which the mediator reads as 'reachable, holds no
    record' -- evidence, under the absence_is_evidence rule. Every vehicle would
    then be reported unregistered or uninsured. A dead node is safe; an empty
    live one quietly produces confident wrong answers.
    """
    if not os.path.exists(DB_PATH) or os.path.getsize(DB_PATH) == 0:
        raise SystemExit(
            f"[{NODE_NAME}] database missing or empty: {DB_PATH}\n"
            f"Copy the {NODE_NAME}.db from the shared build into this folder, then restart.")
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        if not tables:
            raise SystemExit(f"[{NODE_NAME}] {DB_PATH} contains no tables.")
        total = 0
        for t in tables:
            cols = {r[1] for r in con.execute(f'PRAGMA table_info("{t}")')}
            leaked = cols & GLOBAL_ONLY_NAMES
            if leaked:
                raise SystemExit(
                    f"[{NODE_NAME}] table '{t}' uses global-schema column names {sorted(leaked)}.\n"
                    f"That is a stub table, not the shared schema. Replace "
                    f"{os.path.basename(DB_PATH)} with the one from the shared build.")
            total += con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        if total < MIN_ROWS:
            raise SystemExit(
                f"[{NODE_NAME}] {DB_PATH} holds only {total} row(s); expected at least {MIN_ROWS}.\n"
                f"This looks like a stub. Copy in the database from the shared build "
                f"(or set NODE_MIN_ROWS if a tiny database really is intended).")
    finally:
        con.close()
    return tables


TABLES = _check_database()

# Two engines. Unauthenticated traffic runs on a SQLite connection opened
# read-only by the driver, so no query text can write -- including forms that
# defeat prefix checks, such as "WITH x AS (...) DELETE FROM ...".
rw_engine = create_engine(f"sqlite:///{DB_PATH}",
                          connect_args={"check_same_thread": False})
ro_engine = create_engine(f"sqlite:///file:{DB_PATH}?mode=ro&uri=true",
                          connect_args={"check_same_thread": False})


def _fingerprint() -> Optional[str]:
    """Build id from the shared generation run, if this node was given one."""
    try:
        with open(MANIFEST) as fh:
            return json.load(fh).get("build_id")
    except Exception:
        return None


def _schema_digest() -> str:
    insp = inspect(ro_engine)
    sig = {t: [c["name"] for c in insp.get_columns(t)] for t in sorted(insp.get_table_names())}
    return hashlib.sha256(json.dumps(sig, sort_keys=True).encode()).hexdigest()[:12]


def _data_version() -> str:
    """
    Changes whenever the database file is written, by any connection.

    The mediator compares this between calls and rebuilds its plate indexes
    when it moves, so edits made on this laptop -- through the dashboard, the
    SQL console, or DB Browser -- are visible to the next query without a
    restart. A stat() call, so it is cheap enough for the liveness probe.
    """
    parts = []
    for suffix in ("", "-wal", "-journal"):
        path = DB_PATH + suffix
        if os.path.exists(path):
            st = os.stat(path)
            parts.append(f"{suffix}:{st.st_size}:{st.st_mtime_ns}")
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:12]


app = FastAPI(title=f"{NODE_NAME} agency node", version="3.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
# Row payloads over a tunnel are the bottleneck once requests are batched.
app.add_middleware(GZipMiddleware, minimum_size=500)


class SQLRequest(BaseModel):
    query: str
    params: Optional[Dict[str, Any]] = None          # bound, never string-spliced


class FetchRequest(BaseModel):
    table: str
    column: str
    values: List[Any]
    select: Optional[List[str]] = None


def _authorised(tok: Optional[str]) -> bool:
    return TOKEN is not None and tok == TOKEN


def _ident(name: str) -> str:
    """Quote an identifier; reject anything that is not a plain name."""
    if not name or not all(ch.isalnum() or ch == "_" for ch in name):
        raise ValueError(f"illegal identifier: {name!r}")
    return f'"{name}"'


@app.post("/fetch")
def fetch(body: FetchRequest, x_node_token: Optional[str] = Header(default=None)):
    """Batch key lookup.

    One call answers a whole page of vehicles. This is what keeps federation
    cheap: the mediator sends every raw identifier it needs at once instead of
    one request per vehicle per source.
    """
    started = time.perf_counter()
    try:
        tbl, col = _ident(body.table), _ident(body.column)
        cols = ", ".join(_ident(c) for c in body.select) if body.select else "*"
        values = list(dict.fromkeys(body.values))      # de-duplicate, keep order
        if not values:
            return {"success": True, "node": NODE_NAME, "rows": [], "elapsed_ms": 0.0}
        rows: List[Dict[str, Any]] = []
        with ro_engine.connect() as conn:
            # SQLite caps variables per statement (999 on older builds).
            for i in range(0, len(values), 400):
                chunk = values[i:i + 400]
                binds = ", ".join(f":v{j}" for j in range(len(chunk)))
                params = {f"v{j}": v for j, v in enumerate(chunk)}
                sql = text(f"SELECT {cols} FROM {tbl} WHERE {col} IN ({binds})")
                rows.extend(dict(r) for r in conn.execute(sql, params).mappings().all())
        ms = round((time.perf_counter() - started) * 1000, 1)
        log.info("fetch %s(%s) keys=%d rows=%d %sms", body.table, body.column,
                 len(values), len(rows), ms)
        return {"success": True, "node": NODE_NAME, "rows": rows,
                "key_count": len(values), "elapsed_ms": ms}
    except Exception as exc:                                        # noqa: BLE001
        msg = str(getattr(exc, "orig", None) or exc)
        log.warning("fetch failed: %s", msg)
        return {"success": False, "node": NODE_NAME, "error": msg}


@app.post("/sql")
def execute_sql(body: SQLRequest, x_node_token: Optional[str] = Header(default=None)):
    authorised = _authorised(x_node_token)
    engine = rw_engine if authorised else ro_engine
    started = time.perf_counter()
    try:
        with engine.begin() as conn:
            # params are BOUND. Sending them as part of the query string would
            # be an injection hole; dropping them makes every parameterised
            # read fail, which the mediator cannot distinguish from "no record".
            result = conn.execute(text(body.query), body.params or {})
            if result.returns_rows:                 # true for SELECT, WITH, PRAGMA
                payload = {"rows": [dict(r) for r in result.mappings().all()]}
            else:
                payload = {"affected": result.rowcount}
        ms = round((time.perf_counter() - started) * 1000, 1)
        log.info("sql ok %sms auth=%s %.200s", ms, authorised, body.query)
        return {"success": True, "node": NODE_NAME, "elapsed_ms": ms, **payload}
    except Exception as exc:                                        # noqa: BLE001
        msg = str(getattr(exc, "orig", None) or exc)
        if not authorised and "readonly" in msg.lower():
            msg = "write refused: node is read-only without a valid X-Node-Token"
        log.warning("sql error auth=%s %.200s -> %s", authorised, body.query, msg)
        return {"success": False, "node": NODE_NAME, "error": msg}


@app.get("/schema")
def schema():
    """Local schema, so the mediator's matcher can discover this node remotely."""
    insp = inspect(ro_engine)
    tables = {}
    for t in insp.get_table_names():
        tables[t] = {
            "columns": [{"name": c["name"], "type": str(c["type"]),
                         "kind": str(c["type"])} for c in insp.get_columns(t)],
            "primary_key": insp.get_pk_constraint(t).get("constrained_columns", []),
        }
    # "tables" doubles as the shape the older mediator expected (name -> columns).
    return {"node": NODE_NAME, "tables": tables, "schema_digest": _schema_digest()}


@app.get("/health")
def health():
    with ro_engine.connect() as conn:
        counts = {t: conn.execute(text(f'SELECT COUNT(*) FROM "{t}"')).scalar() for t in TABLES}
    return {"status": "ok", "node": NODE_NAME, "tables": counts,
            "rows": sum(counts.values()), "writable": TOKEN is not None,
            "build_id": _fingerprint(), "schema_digest": _schema_digest(),
            "data_version": _data_version()}


@app.get("/auth")
def auth(x_node_token: Optional[str] = Header(default=None)):
    return {"node": NODE_NAME, "writable": TOKEN is not None,
            "valid": _authorised(x_node_token)}


@app.get("/logs")
def logs():
    try:
        with open(os.path.join(HERE, "node.log")) as fh:
            return {"success": True, "logs": fh.readlines()[-80:]}
    except Exception as exc:                                        # noqa: BLE001
        return {"success": False, "error": str(exc)}


@app.get("/")
def dashboard():
    if os.path.exists(DASHBOARD):
        return FileResponse(DASHBOARD, media_type="text/html")
    return health()
