"""
Whole-table reads and single-row writes against the five sources.

Part A's wrappers fetch the rows for one vehicle at a time. The Part B matcher
and the cleansing engine work on complete tables: a register to match
against, and every read and record to check. This gateway serves those
tables, whether a source is a file on this machine or a node on a teammate's
laptop.

Two rules carry over from Part A:

- Columns are reached through the schema mapping by global attribute name.
  Nothing here knows that the insurer calls its plate column
  insured_vehicle_no.
- A source that cannot be reached raises SourceUnavailable. It never returns
  an empty table, because an empty register would make every vehicle look
  unregistered.

Writes use bound parameters and a guard on the old value:

    UPDATE t SET c = :new WHERE pk = :key AND c IS :old

A row someone else changed in the meantime is reported as a conflict, not
overwritten.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
from typing import Any, Dict, Iterable, List, Optional

import node_client

LOCAL_FILES = {"rto": "rto.db", "insurance": "insurance.db", "police": "police.db",
               "camera": "camera.db", "mot": "mot.db"}


class SourceUnavailable(RuntimeError):
    """The source could not be read or written right now."""


def _ident(name: str) -> str:
    if not name or not all(ch.isalnum() or ch == "_" for ch in str(name)):
        raise ValueError(f"illegal identifier: {name!r}")
    return f'"{name}"'


def file_version(path: str) -> str:
    """Same recipe as the node's data_version: changes on every write to the file."""
    parts = []
    for suffix in ("", "-wal", "-journal"):
        p = path + suffix
        if os.path.exists(p):
            st = os.stat(p)
            parts.append(f"{suffix}:{st.st_size}:{st.st_mtime_ns}")
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:12]


class SourceGateway:
    def __init__(self, mapping: Dict, db_dir: str):
        self.mapping = mapping
        self.db_dir = db_dir
        self._pk: Dict[str, str] = {}
        self._lock = threading.Lock()

    # ---- the mapping ----------------------------------------------------
    def sources(self) -> List[str]:
        return list((self.mapping.get("sources") or {}).keys())

    def conf(self, source: str) -> Dict:
        return (self.mapping.get("sources") or {}).get(source) or {}

    def table(self, source: str) -> Optional[str]:
        return self.conf(source).get("table")

    def column(self, source: str, attribute: str) -> Optional[str]:
        info = self.conf(source).get("attributes", {}).get(attribute)
        return info.get("column") if info else None

    def attributes(self, source: str) -> Dict[str, str]:
        return {a: info["column"] for a, info in self.conf(source).get("attributes", {}).items()
                if info and info.get("column")}

    # ---- placement ------------------------------------------------------
    def client(self, source: str):
        return node_client.client_for(source)

    def is_remote(self, source: str) -> bool:
        return self.client(source) is not None

    def path(self, source: str) -> str:
        return os.path.join(self.db_dir, LOCAL_FILES.get(source, f"{source}.db"))

    def placement(self, source: str) -> Dict:
        c = self.client(source)
        return {"source": source, "placement": "remote" if c else "local",
                "url": c.base_url if c else None,
                "writable": bool(c.token) if c else os.path.exists(self.path(source))}

    # ---- reading ----------------------------------------------------------
    def version(self, source: str) -> str:
        """A token that changes whenever the source's data changes."""
        c = self.client(source)
        if c is None:
            if not os.path.exists(self.path(source)):
                raise SourceUnavailable(f"{source}: no local database")
            return file_version(self.path(source))
        try:
            h = c.health(timeout=(4, 8))       # a free tunnel can stall for a few seconds
        except node_client.NodeUnreachable as exc:
            raise SourceUnavailable(str(exc)) from exc
        # an older node without data_version: fall back to its row count
        return str(h.get("data_version") or f"rows:{h.get('rows')}")

    def primary_key(self, source: str) -> str:
        if source in self._pk:
            return self._pk[source]
        table = self.table(source)
        pk = None
        c = self.client(source)
        try:
            if c is None:
                con = sqlite3.connect(f"file:{self.path(source)}?mode=ro", uri=True)
                try:
                    cols = list(con.execute(f"PRAGMA table_info({_ident(table)})"))
                finally:
                    con.close()
                keyed = sorted((r for r in cols if r[5]), key=lambda r: r[5])
                pk = keyed[0][1] if keyed else None
            else:
                info = c.schema().get("tables", {}).get(table, {})
                keys = info.get("primary_key") or []
                pk = keys[0] if keys else None
        except Exception as exc:                                  # noqa: BLE001
            raise SourceUnavailable(f"{source}: cannot read the schema ({exc})") from exc
        if not pk:
            pk = (self.column(source, "sighting_id") or self.column(source, "policy_id")
                  or self.column(source, "vehicle_mark"))
        self._pk[source] = pk
        return pk

    def rows(self, source: str) -> List[Dict[str, Any]]:
        table = self.table(source)
        if not table:
            raise SourceUnavailable(f"{source}: no table mapped")
        sql = f"SELECT * FROM {_ident(table)}"
        c = self.client(source)
        if c is not None:
            try:
                return list(c.sql(sql).get("rows", []))
            except node_client.NodeUnreachable as exc:
                raise SourceUnavailable(str(exc)) from exc
        if not os.path.exists(self.path(source)):
            raise SourceUnavailable(f"{source}: no local database")
        con = sqlite3.connect(self.path(source))
        con.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in con.execute(sql)]
        finally:
            con.close()

    def global_rows(self, source: str) -> List[Dict[str, Any]]:
        """Rows under the global schema: {attribute: value, "_key": pk value, "_row": raw row}."""
        attrs = self.attributes(source)
        pk = self.primary_key(source)
        out = []
        for row in self.rows(source):
            g = {a: row.get(col) for a, col in attrs.items()}
            g["_key"] = row.get(pk)
            g["_row"] = row
            out.append(g)
        return out

    # ---- writing ----------------------------------------------------------
    def execute(self, source: str, sql: str, params: Dict[str, Any]) -> int:
        """Run one write statement; returns the number of rows affected."""
        c = self.client(source)
        if c is not None:
            if not c.token:
                raise SourceUnavailable(
                    f"{source} is a remote node and this mediator has no write token for it "
                    f"(set {source.upper()}_NODE_TOKEN in .env)")
            try:
                data = c.sql(sql, params, write=True)
            except node_client.NodeUnreachable as exc:
                raise SourceUnavailable(str(exc)) from exc
            return int(data.get("affected") or 0)
        with self._lock:
            con = sqlite3.connect(self.path(source), timeout=10)
            try:
                cur = con.execute(sql, params)
                con.commit()
                return cur.rowcount
            finally:
                con.close()

    def update_values(self, source: str, key: Any, changes: Iterable[Dict[str, Any]]) -> int:
        """Set several columns of one row, only if each still holds its old value."""
        changes = list(changes)
        table, pk = self.table(source), self.primary_key(source)
        sets, guards, params = [], [], {"__key": key}
        for i, ch in enumerate(changes):
            col = _ident(ch["column"])
            sets.append(f"{col} = :n{i}")
            guards.append(f"{col} IS :o{i}")
            params[f"n{i}"], params[f"o{i}"] = ch["new"], ch["old"]
        sql = (f"UPDATE {_ident(table)} SET {', '.join(sets)} "
               f"WHERE {_ident(pk)} = :__key AND {' AND '.join(guards)}")
        return self.execute(source, sql, params)

    def delete_row(self, source: str, key: Any) -> int:
        table, pk = self.table(source), self.primary_key(source)
        return self.execute(source, f"DELETE FROM {_ident(table)} WHERE {_ident(pk)} = :k", {"k": key})

    def insert_row(self, source: str, row: Dict[str, Any]) -> int:
        table = self.table(source)
        cols = list(row)
        sql = (f"INSERT INTO {_ident(table)} ({', '.join(_ident(c) for c in cols)}) "
               f"VALUES ({', '.join(f':v{i}' for i in range(len(cols)))})")
        return self.execute(source, sql, {f"v{i}": row[c] for i, c in enumerate(cols)})
