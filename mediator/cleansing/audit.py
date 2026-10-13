"""
The cleansing audit log: every change made, and every decision to leave a
record alone.

It lives in its own file, cleansing.db, and never in mot.db: the schema
matcher reads every table in a source, and a log table there would compete
with the Ministry's report table.

Values are stored as JSON, so None, numbers and strings survive the round trip
exactly. Undo needs that: it writes the old value back only if the record still
holds the value the change wrote.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS change_log (
    change_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_id      TEXT NOT NULL,
    code          TEXT,
    kind          TEXT,
    source        TEXT NOT NULL,
    table_name    TEXT,
    record_key    TEXT,
    op            TEXT NOT NULL,            -- update | delete
    changes_json  TEXT,                     -- [{column, old, new}]
    row_json      TEXT,                     -- the whole row, for deletes
    decided_by    TEXT,                     -- auto | review
    probability   REAL,
    explanation   TEXT,
    evidence_json TEXT,
    applied_at    TEXT NOT NULL,
    undone_at     TEXT
);
CREATE TABLE IF NOT EXISTS decision (
    issue_id     TEXT PRIMARY KEY,
    choice_json  TEXT,                      -- what the reviewer chose
    fingerprint  TEXT,                      -- the record as it was when decided
    note         TEXT,
    decided_at   TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class AuditLog:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with self._con() as con:
            con.executescript(SCHEMA)

    def _con(self):
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        return con

    # ---- changes ------------------------------------------------------------
    def record(self, issue: Dict, op: str, changes: List[Dict], row: Optional[Dict],
               decided_by: str) -> int:
        with self._lock, self._con() as con:
            cur = con.execute(
                "INSERT INTO change_log (issue_id, code, kind, source, table_name, record_key, op, "
                "changes_json, row_json, decided_by, probability, explanation, evidence_json, applied_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (issue["id"], issue.get("code"), issue.get("kind"), issue["source"], issue.get("table"),
                 json.dumps(issue.get("key")), op, json.dumps(changes, default=str),
                 json.dumps(row, default=str) if row is not None else None, decided_by,
                 issue.get("probability"), issue.get("explanation"),
                 json.dumps(issue.get("evidence"), default=str), _now()))
            return cur.lastrowid

    def changes(self, limit: int = 200, include_undone: bool = True) -> List[Dict]:
        q = "SELECT * FROM change_log"
        if not include_undone:
            q += " WHERE undone_at IS NULL"
        q += " ORDER BY change_id DESC LIMIT ?"
        with self._con() as con:
            return [self._row(r) for r in con.execute(q, (limit,))]

    def get(self, change_id: int) -> Optional[Dict]:
        with self._con() as con:
            r = con.execute("SELECT * FROM change_log WHERE change_id = ?", (change_id,)).fetchone()
        return self._row(r) if r else None

    def mark_undone(self, change_id: int):
        with self._lock, self._con() as con:
            con.execute("UPDATE change_log SET undone_at = ? WHERE change_id = ?", (_now(), change_id))

    def counts(self) -> Dict[str, int]:
        with self._con() as con:
            r = con.execute("SELECT COUNT(*), SUM(undone_at IS NULL), SUM(decided_by = 'auto' AND undone_at IS NULL) "
                            "FROM change_log").fetchone()
        return {"changes": r[0] or 0, "in_force": r[1] or 0, "automatic_in_force": r[2] or 0}

    @staticmethod
    def _row(r) -> Dict:
        d = dict(r)
        for k in ("changes_json", "row_json", "evidence_json"):
            raw = d.pop(k)
            d[k[:-5]] = json.loads(raw) if raw else None
        d["key"] = json.loads(d.pop("record_key")) if d.get("record_key") else None
        return d

    # ---- review decisions -----------------------------------------------------
    def decide(self, issue_id: str, choice: Dict, fingerprint: str, note: str = ""):
        with self._lock, self._con() as con:
            con.execute("INSERT OR REPLACE INTO decision (issue_id, choice_json, fingerprint, note, decided_at) "
                        "VALUES (?,?,?,?,?)", (issue_id, json.dumps(choice, default=str), fingerprint, note, _now()))

    def decision(self, issue_id: str) -> Optional[Dict]:
        with self._con() as con:
            r = con.execute("SELECT * FROM decision WHERE issue_id = ?", (issue_id,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["choice"] = json.loads(d.pop("choice_json") or "null")
        return d

    def decisions(self) -> Dict[str, Dict]:
        with self._con() as con:
            rows = con.execute("SELECT * FROM decision").fetchall()
        out = {}
        for r in rows:
            d = dict(r)
            d["choice"] = json.loads(d.pop("choice_json") or "null")
            out[d["issue_id"]] = d
        return out

    def forget(self, issue_id: str):
        with self._lock, self._con() as con:
            con.execute("DELETE FROM decision WHERE issue_id = ?", (issue_id,))

    def reset(self):
        """Forget everything (used when the cluster is rebuilt)."""
        with self._lock, self._con() as con:
            con.execute("DELETE FROM change_log")
            con.execute("DELETE FROM decision")
