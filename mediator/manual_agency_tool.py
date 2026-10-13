"""
Write straight into the police register, bypassing the mediator entirely.

The point of this tool is source autonomy: an agency owns its data and can
change it without asking the integration layer for permission. The mediator
holds nothing, so the change shows up on its very next query.

It works whether the police register sits on this machine or on a teammate's.
With POLICE_NODE_URL configured it talks to that node over HTTP, using the
police register's own column names either way -- the mediator's global
vocabulary (vehicle_mark, is_stolen) means nothing here.

    python manual_agency_tool.py --add DL3CAB1234 --case FIR/2026/0042
    python manual_agency_tool.py --fetch DL3CAB1234
    python manual_agency_tool.py --list
"""
import argparse
import json
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE = "theft_and_scrap_register"

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(HERE, ".env"))
except Exception:                                           # noqa: BLE001
    pass

NODE_URL = (os.environ.get("POLICE_NODE_URL") or "").strip().rstrip("/")
NODE_TOKEN = os.environ.get("POLICE_NODE_TOKEN") or None
DB_PATH = os.path.join(HERE, "police.db")


def _remote(query, params=None):
    import requests
    headers = {"X-Node-Token": NODE_TOKEN} if NODE_TOKEN else {}
    resp = requests.post(f"{NODE_URL}/sql",
                         json={"query": query, "params": params or {}},
                         headers=headers, timeout=20)
    data = resp.json()
    if not data.get("success"):
        raise RuntimeError(data.get("error", "unknown error"))
    return data


def _local(query, params=None, write=False):
    if not os.path.exists(DB_PATH):
        raise RuntimeError(
            f"{DB_PATH} not found, and POLICE_NODE_URL is not set. Either this "
            f"machine holds the police register, or .env should point at the "
            f"node that does.")
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        named = {k: v for k, v in (params or {}).items()}
        cur = con.execute(query.replace(":", ":"), named)
        if write:
            con.commit()
            return {"affected": cur.rowcount}
        return {"rows": [dict(r) for r in cur.fetchall()]}
    finally:
        con.close()


def run(query, params=None, write=False):
    if NODE_URL:
        return _remote(query, params)
    return _local(query, params, write)


def where():
    return f"the police node at {NODE_URL}" if NODE_URL else f"the local {os.path.basename(DB_PATH)}"


def add(plate, case_ref):
    print(f"\nAdding {plate} to {where()}, as the police would")
    try:
        run(f"INSERT INTO {TABLE} (plate_marking, reported_stolen, case_ref) "
            f"VALUES (:p, :s, :c)",
            {"p": plate, "s": 1, "c": case_ref}, write=True)
    except Exception as exc:                                # noqa: BLE001
        if "UNIQUE" in str(exc).upper():
            print(f"  {plate} is already on the register.")
            return
        print(f"  Could not add it: {exc}")
        return
    print("  Done. The mediator was not told.")
    print(f"  If {plate} was already known to another agency, query it in the")
    print("  mediator now and it comes back stolen, with no restart needed.")
    print("  If this plate is new to the whole system, the mediator has no")
    print("  identity for it yet: POST /api/v1/sync (or the button on the")
    print("  dashboard) rebuilds the linkage index and it appears.")


def fetch(plate):
    print(f"\nReading {plate} from {where()}")
    data = run(f"SELECT * FROM {TABLE} WHERE plate_marking = :p", {"p": plate})
    rows = data.get("rows", [])
    if not rows:
        print("  No entry. To the mediator this absence is evidence: "
              "nothing adverse is on record.")
        return
    print(json.dumps(rows, indent=2, default=str))


def listing(limit):
    data = run(f"SELECT * FROM {TABLE} LIMIT {int(limit)}")
    rows = data.get("rows", [])
    print(f"\n{len(rows)} entries from {where()}")
    for r in rows:
        print(f"  {r.get('plate_marking'):16} stolen={r.get('reported_stolen')!s:6} "
              f"case={r.get('case_ref')}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--add", metavar="PLATE")
    ap.add_argument("--case", default="FIR/2026/0001")
    ap.add_argument("--fetch", metavar="PLATE")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--limit", type=int, default=20)
    args = ap.parse_args()

    try:
        if args.add:
            add(args.add, args.case)
        elif args.fetch:
            fetch(args.fetch)
        elif args.list:
            listing(args.limit)
        else:
            ap.print_help()
    except Exception as exc:                                # noqa: BLE001
        sys.exit(f"\n{exc}")
