"""
Context discovery inside one agency database: the node's half of query pushdown.

The mediator sends a sub-query -- anchors such as "plate DL01S4259", "FIR
FIR/2025/4481", "person named Vihaan Chaudhry", or a filter on one table --
and this module answers it here, on the node:

1. Anchor rows. Each anchor becomes indexed SQL on this database's own
   tables. A plate is compared with spaces and hyphens removed (an expression
   index makes that a B-tree search); a name is blocked by token and scored
   with Jaro-Winkler, the way Week 9 blocks before it compares.
2. The schema graph, discovered, not configured. Declared foreign keys come
   from PRAGMA foreign_key_list. Undeclared ones are found from the data as
   inclusion dependencies: if (nearly) every value of A.x occurs in the
   primary key B.y, then A.x references B.y. Columns carrying the same kind of
   key (two plate columns) are joined too.
3. A walk outwards from the anchors along those edges, two hops by default.
   Every row reached gets a relevance score: its parent's score times a decay
   per hop, an edge weight, and a fan-out penalty -- a parent with 3,000
   children (an RTO office, a traffic offence) says little about any one of
   them. A parent with more children than the fan-out cap is not expanded at
   all; the node reports how many there were and ships none. A row that
   mentions a query term scores higher; one outside the query's time window
   lower.
4. Only the best rows go back, with the keys found in them that mean
   something in another database (plates, FIR numbers, phones, names...), so
   the mediator can carry the search to the next node.

The node never ships a table. What it ships is bounded by the request's
limit, whatever the size of the database: that is the answer to "there could
be millions of records".

Standard library only.
"""
from __future__ import annotations

import heapq
import math
import re
import sqlite3
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

NUM = re.compile(r"\D")
TIME_TYPES = ("DATE", "DATETIME", "TIMESTAMP")
KEY_PATTERNS = {
    "fir": re.compile(r"^FIR/\d{4}/\d+$"),
    "challan": re.compile(r"^[A-Z]{2}\d{12}$"),
    "claim": re.compile(r"^CLM-\d{7}$"),
    "policy": re.compile(r"^POL-\d{8}$"),
    "chassis": re.compile(r"^[A-Z0-9]{11,17}$"),
}
EDGE_WEIGHT = {"fk_out": 1.0, "fk_in": 0.9, "ind_out": 0.9, "ind_in": 0.85, "key": 0.8}


# ---------------------------------------------------------------- values
def plate_key(v) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(v or "").upper())


def phone_key(v) -> Optional[str]:
    d = NUM.sub("", str(v or ""))
    if len(d) < 10:
        return None
    d = d[-10:]
    return d if d[0] in "6789" else None


def norm_key(ktype: str, v) -> Optional[str]:
    if v is None or v == "":
        return None
    if ktype == "plate":
        k = plate_key(v)
        ok = 6 <= len(k) <= 11 and (k[:2].isalpha() or "BH" in k) and any(c.isdigit() for c in k)
        return k if ok else None
    if ktype == "phone":
        return phone_key(v)
    if ktype == "read":
        try:
            return str(int(v))
        except (TypeError, ValueError):
            return None
    if ktype in ("person", "fir_ref", "email", "engine"):
        text = " ".join(str(v).split())
        return text or None
    k = str(v).strip().upper() if ktype in ("challan", "chassis") else str(v).strip()
    pat = KEY_PATTERNS.get(ktype)
    if pat and not pat.match(k):
        return None
    return k


def jaro_winkler(a: str, b: str) -> float:
    a, b = a.lower(), b.lower()
    if a == b:
        return 1.0
    la, lb = len(a), len(b)
    if not la or not lb:
        return 0.0
    rng = max(la, lb) // 2 - 1
    ma, mb = [False] * la, [False] * lb
    m = 0
    for i, ca in enumerate(a):
        lo, hi = max(0, i - rng), min(lb, i + rng + 1)
        for j in range(lo, hi):
            if not mb[j] and b[j] == ca:
                ma[i] = mb[j] = True
                m += 1
                break
    if not m:
        return 0.0
    t, k = 0, 0
    for i in range(la):
        if ma[i]:
            while not mb[k]:
                k += 1
            if a[i] != b[k]:
                t += 1
            k += 1
    j = (m / la + m / lb + (m - t / 2) / m) / 3
    p = 0
    for x, y in zip(a[:4], b[:4]):
        if x != y:
            break
        p += 1
    return j + p * 0.1 * (1 - j)


TITLES = {"mr", "mrs", "ms", "shri", "sh", "smt", "dr", "late", "kumari", "km"}


SHORT_FORMS = {"mohd": "mohammad", "md": "mohammad", "mohd.": "mohammad", "kr": "kumar"}


def _name_tokens(text: str) -> List[str]:
    toks = [t for t in re.split(r"[\s\.,]+", (text or "").lower()) if t and t not in TITLES]
    return [SHORT_FORMS.get(t, t) for t in toks]


def _token_sim(x: str, y: str) -> float:
    if len(x) == 1 or len(y) == 1:                      # an initial
        return 0.9 if x[0] == y[0] else 0.0
    return jaro_winkler(x, y)


def name_similarity(a: str, b: str) -> float:
    """Two personal names, compared first-name to first-name and surname to surname.

    Jaro-Winkler on whole strings rates "Siddharth Prasad" and "Siddharth
    Sharma" above 0.9 because of the long shared prefix, so names are compared
    by part: both the first name and the surname must agree, an initial agrees
    with any name it starts, and a name written surname-first is tried both
    ways. The score is the mean of the two parts, pulled down when the weaker
    part disagrees.
    """
    ta, tb = _name_tokens(a), _name_tokens(b)
    if not ta or not tb:
        return 0.0
    if len(ta) == 1 or len(tb) == 1:
        return round(max(_token_sim(x, y) for x in ta for y in tb) * 0.85, 4)
    best = 0.0
    for fa, la in ((ta[0], ta[-1]), (ta[-1], ta[0])):
        sf, sl = _token_sim(fa, tb[0]), _token_sim(la, tb[-1])
        score = (sf + sl) / 2 - 0.5 * max(0.0, 0.85 - min(sf, sl))
        best = max(best, score)
    return round(max(0.0, best), 4)


# ---------------------------------------------------------------- graph
class SchemaGraph:
    """Tables, primary keys, time columns and FK-PK edges of one database."""

    def __init__(self, con: sqlite3.Connection, discover: bool = True):
        self.tables: Dict[str, Dict] = {}
        self.edges: List[Dict] = []
        started = time.perf_counter()
        names = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        for t in names:
            cols = con.execute(f'PRAGMA table_info("{t}")').fetchall()
            pk = [c[1] for c in sorted(cols, key=lambda c: c[5]) if c[5]]
            uniques = set()
            for idx in con.execute(f'PRAGMA index_list("{t}")').fetchall():
                if idx[2]:                                         # unique index
                    icols = [r[2] for r in con.execute(f'PRAGMA index_info("{idx[1]}")').fetchall()]
                    if len(icols) == 1 and icols[0]:
                        uniques.add(icols[0])
            if len(pk) == 1:
                uniques.add(pk[0])
            rows = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            self.tables[t] = {
                "columns": [{"name": c[1], "type": (c[2] or "").upper()} for c in cols],
                "pk": pk, "unique": sorted(uniques), "rows": rows,
                "time_columns": [c[1] for c in cols if any(x in (c[2] or "").upper() for x in TIME_TYPES)],
                "text_columns": [c[1] for c in cols if "CHAR" in (c[2] or "").upper() or "TEXT" in (c[2] or "").upper()],
            }
        declared = set()
        for t in names:
            for fk in con.execute(f'PRAGMA foreign_key_list("{t}")').fetchall():
                to_table, from_col, to_col = fk[2], fk[3], fk[4]
                if to_table in self.tables and from_col:
                    to_col = to_col or (self.tables[to_table]["pk"] or [None])[0]
                    self.edges.append({"from": t, "from_col": from_col, "to": to_table, "to_col": to_col,
                                       "kind": "declared", "containment": None})
                    declared.add((t, from_col))
        if discover:
            self._discover(con, declared)
        self.ms = round((time.perf_counter() - started) * 1000, 1)

    def _discover(self, con, declared, sample=60, threshold=0.95):
        """Undeclared foreign keys, found as inclusion dependencies in the data."""
        targets = [(t, c) for t, spec in self.tables.items() for c in spec["unique"]]
        for t, spec in self.tables.items():
            for col in spec["text_columns"]:
                if (t, col) in declared or col in spec["unique"]:
                    continue
                vals = [r[0] for r in con.execute(
                    f'SELECT DISTINCT "{col}" FROM "{t}" WHERE "{col}" IS NOT NULL AND LENGTH("{col}") >= 4 LIMIT ?',
                    (sample,))]
                if len(vals) < 5:
                    continue
                for tt, tc in targets:
                    if tt == t:
                        continue
                    marks = ",".join("?" * len(vals))
                    hit = con.execute(f'SELECT COUNT(DISTINCT "{tc}") FROM "{tt}" WHERE "{tc}" IN ({marks})',
                                      vals).fetchone()[0]
                    if hit / len(vals) < threshold:
                        continue
                    total, inside = con.execute(
                        f'SELECT COUNT(DISTINCT a."{col}"), COUNT(DISTINCT b."{tc}") FROM "{t}" a '
                        f'LEFT JOIN "{tt}" b ON b."{tc}" = a."{col}" WHERE a."{col}" IS NOT NULL').fetchone()
                    share = inside / total if total else 0
                    if share >= threshold:
                        self.edges.append({"from": t, "from_col": col, "to": tt, "to_col": tc,
                                           "kind": "discovered", "containment": round(share, 3)})

    def roles(self, keymap: Dict) -> Dict[str, str]:
        """Each table's role in the walk, read off the schema.

        link    two or more foreign keys out (ownership, fir_party, policy_holding):
                an association, so passing through it is not a hop of its own;
        lookup  referenced by others, refers to nothing, holds no key and no date
                (rto_office, traffic_offence, gantry): reported, never walked
                through -- two vehicles registered at the same office are not
                related by that;
        entity  everything else.
        """
        out_deg = defaultdict(int)
        for e in self.edges:
            out_deg[e["from"]] += 1
        keyed = {t for cols in keymap.values() for t, _c in cols}
        roles = {}
        for t, spec in self.tables.items():
            if out_deg[t] >= 2:
                roles[t] = "link"
            elif out_deg[t] == 0 and not spec["time_columns"] and t not in keyed:
                roles[t] = "lookup"
            else:
                roles[t] = "entity"
        return roles

    def describe(self, keymap: Optional[Dict] = None) -> Dict:
        out = {"tables": self.tables, "edges": self.edges, "discovery_ms": self.ms}
        if keymap is not None:
            out["roles"] = self.roles(keymap)
        return out


# ---------------------------------------------------------------- engine
class ContextEngine:
    ANCHOR_CAP = 200
    MAX_REACHED = 3000          # a hard stop for the walk, whatever the request says

    def __init__(self, con_factory, graph: SchemaGraph):
        self.connect = con_factory
        self.g = graph

    # ---- helpers ----
    def _ident(self, table: str, col: Optional[str] = None):
        if table not in self.g.tables:
            raise ValueError(f"unknown table {table!r}")
        if col is not None and col not in {c["name"] for c in self.g.tables[table]["columns"]}:
            raise ValueError(f"unknown column {table}.{col}")

    @staticmethod
    def _pk_of(spec, row) -> str:
        if spec["pk"]:
            return "|".join(str(row.get(c)) for c in spec["pk"])
        return f"rowid:{row.get('_rowid')}"

    def _fetch(self, con, table, where, params, cap, plan, order=None):
        sql = f'SELECT rowid AS _rowid, * FROM "{table}" WHERE {where}'
        if order:
            sql += f" ORDER BY {order}"
        sql += f" LIMIT {int(cap) + 1}"
        rows = [dict(r) for r in con.execute(sql, params).fetchall()]
        plan.append({"sql": sql, "params": len(params), "rows": min(len(rows), cap)})
        return rows[:cap], len(rows) > cap

    def _count(self, con, table, where, params, plan):
        sql = f'SELECT COUNT(*) FROM "{table}" WHERE {where}'
        n = con.execute(sql, params).fetchone()[0]
        plan.append({"sql": sql, "params": len(params), "rows": n, "count_only": True})
        return n

    @staticmethod
    def _plate_sql(col):
        return f"UPPER(REPLACE(REPLACE(\"{col}\", ' ', ''), '-', ''))"

    @staticmethod
    def _phone_sql(col):
        return (f"REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(\"{col}\", ' ', ''), '-', ''), '+', ''), '.', ''), "
                f"'Mob', '')")

    def _time_predicate(self, table, since, until, params):
        tcols = self.g.tables[table]["time_columns"]
        if not tcols or not (since or until):
            return ""
        col = tcols[0]
        out = ""
        if since:
            params["_since"] = since
            out += f' AND "{col}" >= :_since'
        if until:
            params["_until"] = until
            out += f' AND "{col}" <= :_until'
        return out

    # ---- anchors ----
    def anchor_rows(self, con, anchor: Dict, keymap: Dict, plan: List, estimate=False):
        """Rows matching one anchor: [(table, row, similarity)], plus counts."""
        atype = anchor.get("type")
        out, counts = [], []
        if atype == "filter":
            table = anchor["table"]
            self._ident(table)
            clauses, params = [], {}
            for i, cond in enumerate(anchor.get("where") or []):
                col, op = cond[0], str(cond[1]).lower()
                val = cond[2] if len(cond) > 2 else None
                self._ident(table, col)
                p = f"p{i}"
                if op in ("=", "!=", "<", "<=", ">", ">="):
                    clauses.append(f'"{col}" {op} :{p}')
                    params[p] = val
                elif op in ("like", "contains"):
                    clauses.append(f'LOWER("{col}") LIKE :{p}')
                    params[p] = f"%{str(val).lower()}%"
                elif op == "in":
                    keys = [f"{p}_{j}" for j in range(len(val))]
                    clauses.append(f'"{col}" IN ({", ".join(":" + k for k in keys)})')
                    params.update(dict(zip(keys, val)))
                elif op == "plate_in":
                    keys = [f"{p}_{j}" for j in range(len(val))]
                    clauses.append(f'{self._plate_sql(col)} IN ({", ".join(":" + k for k in keys)})')
                    params.update(dict(zip(keys, [plate_key(v) for v in val])))
                elif op == "between":
                    clauses.append(f'"{col}" BETWEEN :{p}a AND :{p}b')
                    params[p + "a"], params[p + "b"] = val[0], val[1]
                elif op == "null":
                    clauses.append(f'"{col}" IS NULL')
                elif op == "notnull":
                    clauses.append(f'"{col}" IS NOT NULL')
                else:
                    raise ValueError(f"unknown operator {op!r}")
            where = " AND ".join(clauses) or "1=1"
            where += self._time_predicate(table, anchor.get("since"), anchor.get("until"), params)
            n = self._count(con, table, where, params, plan)
            counts.append({"table": table, "matched": n, "anchor": anchor.get("label") or "filter"})
            if not estimate and n:
                order = None
                tcols = self.g.tables[table]["time_columns"]
                if tcols:
                    order = f'"{tcols[0]}" DESC'
                rows, _trunc = self._fetch(con, table, where, params, anchor.get("cap") or self.ANCHOR_CAP, plan, order)
                out += [(table, r, 1.0) for r in rows]
            return out, counts
        columns = keymap.get(atype) or []
        values = [v for v in (anchor.get("values") or []) if v not in (None, "")]
        if not values:
            return out, counts
        for table, col in columns:
            if table not in self.g.tables:
                continue
            self._ident(table, col)
            params: Dict[str, Any] = {}
            if atype == "plate":
                keys = sorted({plate_key(v) for v in values if plate_key(v)})
                if not keys:
                    continue
                params = {f"v{i}": k for i, k in enumerate(keys)}
                where = f'{self._plate_sql(col)} IN ({", ".join(":" + k for k in params)})'
            elif atype == "phone":
                keys = sorted({phone_key(v) for v in values if phone_key(v)})
                if not keys:
                    continue
                params = {f"v{i}": "%" + k for i, k in enumerate(keys)}
                where = " OR ".join(f"{self._phone_sql(col)} LIKE :{k}" for k in params)
                where = f"({where})"
            elif atype == "fir_ref":
                # an insurer types the FIR number its own way ("FIR No. 4481/2025, PS ...",
                # "4481/25"): match on the case number and the year; the mediator verifies
                conds = []
                for i, v in enumerate(values):
                    m = re.match(r"^FIR/(\d{4})/(\d+)$", str(v))
                    if not m:
                        continue
                    year, num = m.groups()
                    params.update({f"n{i}": f"%{num}%", f"y{i}": f"%{year}%", f"z{i}": f"%/{year[2:]}%"})
                    conds.append(f'("{col}" LIKE :n{i} AND ("{col}" LIKE :y{i} OR "{col}" LIKE :z{i}))')
                if not conds:
                    continue
                where = "(" + " OR ".join(conds) + ")"
            elif atype == "person":
                # block on name tokens, compare after
                toks = sorted({t for v in values for t in re.split(r"[\s\.]+", str(v).lower()) if len(t) >= 3})
                if not toks:
                    continue
                params = {f"v{i}": f"%{t[:4]}%" for i, t in enumerate(toks)}
                where = "(" + " OR ".join(f'LOWER("{col}") LIKE :{k}' for k in params) + ")"
            else:
                keys = [norm_key(atype, v) or str(v) for v in values]
                if atype == "read":
                    keys = [int(k) for k in keys if str(k).isdigit()]
                params = {f"v{i}": k for i, k in enumerate(keys)}
                where = f'"{col}" IN ({", ".join(":" + k for k in params)})'
            where += self._time_predicate(table, anchor.get("since"), anchor.get("until"), params)
            n = self._count(con, table, where, params, plan)
            counts.append({"table": table, "column": col, "matched": n, "anchor": atype})
            if estimate or not n:
                continue
            rows, _trunc = self._fetch(con, table, where, params, anchor.get("cap") or self.ANCHOR_CAP, plan)
            for r in rows:
                sim = 1.0
                if atype == "person":
                    sim = max(name_similarity(str(v), str(r.get(col) or "")) for v in values)
                    if sim < float(anchor.get("threshold") or 0.85):
                        continue
                elif atype == "fir_ref":
                    sim = 0.9                      # a pattern match, not an exact key
                out.append((table, r, sim))
        return out, counts

    # ---- the walk ----
    def neighbours(self, con, table, row, keymap, fanout_cap, plan, summaries):
        """[(table, row, edge kind, via text, fanout)] one hop from a row."""
        found = []
        for e in self.g.edges:
            if e["from"] == table:                          # child -> parent: at most one row
                v = row.get(e["from_col"])
                if v is None:
                    continue
                rows, _ = self._fetch(con, e["to"], f'"{e["to_col"]}" = :v', {"v": v}, 3, plan)
                kind = "fk_out" if e["kind"] == "declared" else "ind_out"
                for r in rows:
                    found.append((e["to"], r, kind, f'{table}.{e["from_col"]} -> {e["to"]}.{e["to_col"]}', 1))
            if e["to"] == table:                            # parent -> children: may be many
                v = row.get(e["to_col"])
                if v is None:
                    continue
                n = self._count(con, e["from"], f'"{e["from_col"]}" = :v', {"v": v}, plan)
                kind = "fk_in" if e["kind"] == "declared" else "ind_in"
                via = f'{table}.{e["to_col"]} <- {e["from"]}.{e["from_col"]}'
                if n > fanout_cap:
                    summaries.append({"table": e["from"], "via": via, "count": n, "of": f"{table}:{v}",
                                      "reason": f"{n} rows exceed the fan-out cap of {fanout_cap}; not shipped"})
                    continue
                if n:
                    rows, _ = self._fetch(con, e["from"], f'"{e["from_col"]}" = :v', {"v": v}, fanout_cap, plan)
                    found += [(e["from"], r, kind, via, n) for r in rows]
        # same kind of key in another table of this database (two plate columns)
        for ktype, cols in keymap.items():
            if ktype not in ("plate", "fir", "challan", "read", "chassis"):
                continue
            mine = [c for t, c in cols if t == table]
            for col in mine:
                key = norm_key(ktype, row.get(col))
                if not key:
                    continue
                for t2, c2 in cols:
                    if t2 == table or t2 not in self.g.tables:
                        continue
                    if any(e for e in self.g.edges if {(e["from"], e["from_col"]), (e["to"], e["to_col"])} ==
                           {(table, col), (t2, c2)}):
                        continue                              # already an FK edge
                    if ktype == "plate":
                        where, params = f"{self._plate_sql(c2)} = :v", {"v": key}
                    elif ktype == "read":
                        where, params = f'"{c2}" = :v', {"v": int(key)}
                    else:
                        where, params = f'"{c2}" = :v', {"v": key}
                    n = self._count(con, t2, where, params, plan)
                    if not n:
                        continue
                    via = f"{table}.{col} = {t2}.{c2} (same {ktype})"
                    if n > fanout_cap:
                        summaries.append({"table": t2, "via": via, "count": n, "of": f"{table}:{key}",
                                          "reason": f"{n} rows exceed the fan-out cap; not shipped"})
                        continue
                    rows, _ = self._fetch(con, t2, where, params, fanout_cap, plan)
                    found += [(t2, r, "key", via, n) for r in rows]
        return found

    @staticmethod
    def _mentions(row, terms) -> bool:
        if not terms:
            return False
        text = " ".join(str(v).lower() for k, v in row.items() if isinstance(v, str))
        return any(t in text for t in terms)

    def _in_window(self, table, row, window) -> Optional[bool]:
        if not window:
            return None
        tcols = self.g.tables[table]["time_columns"]
        vals = [str(row.get(c))[:10] for c in tcols if row.get(c)]
        if not vals:
            return None
        lo, hi = (window.get("from") or "0000")[:10], (window.get("to") or "9999")[:10]
        return any(lo <= v <= hi for v in vals)

    def run(self, req: Dict) -> Dict:
        started = time.perf_counter()
        keymap = req.get("keymap") or {}
        hops = int(req.get("hops", 2))
        decay = float(req.get("decay", 0.7))
        min_score = float(req.get("min_score", 0.15))
        limit = int(req.get("limit", 120))
        fanout_cap = int(req.get("fanout_cap", 25))
        terms = [t.lower() for t in (req.get("terms") or []) if len(t) >= 3]
        window = req.get("window")
        estimate = bool(req.get("estimate_only"))
        plan: List[Dict] = []
        summaries: List[Dict] = []
        con = self.connect()
        try:
            best: Dict[Tuple[str, str], Dict] = {}
            anchor_counts = []
            for a in req.get("anchors") or []:
                rows, counts = self.anchor_rows(con, a, keymap, plan, estimate)
                anchor_counts += counts
                for table, r, sim in rows:
                    spec = self.g.tables[table]
                    key = (table, self._pk_of(spec, r))
                    score = float(a.get("weight", 1.0)) * sim
                    if key not in best or best[key]["score"] < score:
                        best[key] = {"table": table, "pk": key[1], "row": r, "score": round(score, 4), "hop": 0,
                                     "via": f"anchor: {a.get('label') or a.get('type')}", "parent": None}
            if estimate:
                return {"estimate": anchor_counts, "stats": {"ms": round((time.perf_counter() - started) * 1000, 1),
                                                              "statements": len(plan)}, "plan": plan[:30]}
            roles = self.g.roles(keymap)
            heap = [(-x["score"], i, x) for i, x in enumerate(best.values())]
            heapq.heapify(heap)
            tick = len(heap)
            expanded = set()
            while heap and len(best) < self.MAX_REACHED:
                neg, _, item = heapq.heappop(heap)
                key0 = (item["table"], item["pk"])
                if key0 in expanded or best[key0] is not item or roles[item["table"]] == "lookup":
                    continue
                expanded.add(key0)
                for t2, r2, kind, via, fan in self.neighbours(con, item["table"], item["row"], keymap,
                                                              fanout_cap, plan, summaries):
                    into_link = roles.get(t2) == "link"
                    hop = item["hop"] + (0 if into_link else 1)
                    if hop > hops:
                        continue
                    spec = self.g.tables[t2]
                    key = (t2, self._pk_of(spec, r2))
                    s = item["score"] * (1.0 if into_link else decay) * EDGE_WEIGHT[kind]
                    s /= 1.0 + math.log2(max(1, fan)) / 2.0           # fan-out penalty
                    if self._mentions(r2, terms):
                        s *= 1.25
                    if self._in_window(t2, r2, window) is False:
                        s *= 0.5
                    s = round(min(s, 1.0), 4)
                    if s < min_score:
                        continue
                    if key not in best or best[key]["score"] < s:
                        best[key] = {"table": t2, "pk": key[1], "row": r2, "score": s, "hop": hop, "via": via,
                                     "parent": f'{item["table"]}:{item["pk"]}', "role": roles.get(t2)}
                        tick += 1
                        heapq.heappush(heap, (-s, tick, best[key]))
            ranked = sorted(best.values(), key=lambda x: (x["hop"] > 0, -x["score"]))
            anchors = [x for x in ranked if x["hop"] == 0]
            others = [x for x in ranked if x["hop"] > 0]
            kept = anchors[:limit] + others[:max(0, limit - min(len(anchors), limit))]
            # keys that mean something in other databases
            keys: Dict[str, Dict[str, Dict]] = defaultdict(dict)
            nearest = {}
            if req.get("nearest_keys"):
                # only the keys of the rows nearest the anchors: for a selection, the plates
                # of the matching rows themselves, not of everything the walk reached
                for item in kept:
                    for ktype, cols in keymap.items():
                        if any(t == item["table"] and norm_key(ktype, item["row"].get(c)) for t, c in cols):
                            nearest[ktype] = min(nearest.get(ktype, 99), item["hop"])
            for item in kept:
                for ktype, cols in keymap.items():
                    if nearest and item["hop"] != nearest.get(ktype, item["hop"]):
                        continue
                    for t, c in cols:
                        if t != item["table"]:
                            continue
                        k = norm_key(ktype, item["row"].get(c))
                        if not k:
                            continue
                        cur = keys[ktype].get(k)
                        if not cur or cur["score"] < item["score"]:
                            keys[ktype][k] = {"value": k, "score": item["score"], "from": f"{t}.{c}",
                                              "row": f'{item["table"]}:{item["pk"]}'}
            rows_out = []
            for item in kept:
                row = {k: v for k, v in item["row"].items() if k != "_rowid"}
                rows_out.append({"table": item["table"], "pk": item["pk"], "score": item["score"], "hop": item["hop"],
                                 "via": item["via"], "parent": item["parent"],
                                 "role": item.get("role") or roles.get(item["table"]), "data": row})
            if req.get("keys_only"):
                rows_out = []                   # a selection ships its keys, not its rows
            examined = sum(p["rows"] for p in plan)
            return {
                "rows": rows_out,
                "keys": {k: sorted(v.values(), key=lambda x: -x["score"]) for k, v in keys.items()},
                "anchors": anchor_counts,
                "summaries": summaries[:40],
                "stats": {"ms": round((time.perf_counter() - started) * 1000, 1), "statements": len(plan),
                          "rows_examined": examined, "rows_reached": len(best), "rows_returned": len(rows_out),
                          "table_rows": {t: s["rows"] for t, s in self.g.tables.items()},
                          "truncated": max(0, len(best) - len(rows_out))},
                "plan": plan[:60],
            }
        finally:
            con.close()

    def explain(self, sql: str, params: Dict) -> List[str]:
        con = self.connect()
        try:
            return [r[-1] for r in con.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()]
        finally:
            con.close()
