"""
Phase 3 build: one command, run once on the mediator laptop, in the mediator folder.

    python -m phase3.build                 expand the databases, write the documents,
                                           re-package the node bundles
    python -m phase3.build --bundles-only  re-zip dist/ after a change to the node code
    python -m phase3.build --workers 4     more processes for the OCR of the scans

What it does, in order:

1. expand.py   adds the Phase 3 tables to all five agency databases (the Part A
               registers are read, never changed, so the build id stays the same)
2. corpus.py   writes each agency's documents and the news/social corpus into
               phase3_docs/<node>/, OCRs the scans, and builds each node's index
3. examples    picks example questions that have answers in this data
4. manifest    records the Phase 3 tables and an expansion id that every node
               reports on /health, so a node still on the Part B bundle shows up
5. bundles     re-packages dist/node-rto.zip, node-insurance.zip, node-police.zip
               with the expanded database, the agency's documents and the new
               node code; send each teammate their zip again
6. snapshot    camera.db and mot.db as reset_demo.py restores them

Like the Part A build, it is deterministic and is meant to run once: the
teammates must run what this laptop shipped, not a rebuild of their own.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from phase3 import corpus, examples, expand, schema       # noqa: E402

AGENCY_DBS = {"rto": "rto.db", "insurance": "insurance.db", "police": "police.db", "camera": "camera.db",
              "mot": "mot.db"}


def table_counts(here: str = HERE):
    out = {}
    for name, db in AGENCY_DBS.items():
        con = sqlite3.connect(f"file:{os.path.join(here, db)}?mode=ro", uri=True)
        try:
            tables = [r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            out[name] = {t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
        finally:
            con.close()
    return out


def update_manifest(here: str = HERE):
    path = os.path.join(here, "manifest.json")
    with open(path) as fh:
        manifest = json.load(fh)
    counts = table_counts(here)
    docs = {}
    for node in corpus.NODES:
        cat = os.path.join(here, corpus.OUT, node, "catalog.jsonl")
        if os.path.exists(cat):
            with open(cat, encoding="utf-8") as fh:
                docs[node] = sum(1 for _ in fh)
    digest = hashlib.sha256(json.dumps({"tables": counts, "docs": docs}, sort_keys=True).encode()).hexdigest()[:12]
    manifest["phase3"] = {
        "expansion_id": digest,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "reference_date": expand.reference_date(here).isoformat(),
        "tables": {n: sorted(t) for n, t in counts.items()},
        "rows": counts,
        "documents": docs,
    }
    with open(path, "w") as fh:
        json.dump(manifest, fh, indent=2)
    return manifest


def bundles(here: str = HERE):
    """Re-package the teammates' bundles. The Part A build id is kept; the row
    counts are today's (the register gained the 12 sample-photo vehicles)."""
    import cluster_build
    with open(os.path.join(here, "manifest.json")) as fh:
        manifest = json.load(fh)
    per_source = {}
    for name, spec in cluster_build.NODES.items():
        path = os.path.join(here, spec["db"])
        per_source[name] = {"table": spec["table"], "rows": cluster_build._row_count(path, spec["table"]),
                            "fingerprint": cluster_build._table_fingerprint(path, spec["table"])}
    print(f"Packaging the Phase 3 node bundles (build {manifest['build_id']}, "
          f"expansion {(manifest.get('phase3') or {}).get('expansion_id')})")
    cluster_build.package_nodes(manifest, per_source, cluster_build.DEFAULT_LOCAL, "dist")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workers", type=int, default=2, help="processes for the OCR of scans (default 2)")
    ap.add_argument("--bundles-only", action="store_true", help="only re-package dist/ (node code changed)")
    ap.add_argument("--no-reset", action="store_true", help="expand the databases as they are now")
    args = ap.parse_args(argv)
    started = time.time()
    if args.bundles_only:
        bundles()
        return
    if not args.no_reset:
        # Start from the shipped data, not from a practice run's edits.
        import reset_demo
        print("Resetting to the shipped data first (python reset_demo.py):")
        reset_demo.restore()
        print()
    expand.Expansion(HERE).run()
    print()
    corpus.Corpus(HERE, workers=args.workers).run()
    ex = examples.write(HERE)
    print(f"\n{len(ex)} example questions written to phase3/examples.json")
    m = update_manifest(HERE)
    p3 = m["phase3"]
    print(f"\nExpansion {p3['expansion_id']} (Part A build id {m['build_id']} unchanged)")
    for n, tables in p3["tables"].items():
        print(f"  {n:<10} {len(tables)} tables: {', '.join(tables)}")
    print()
    bundles()
    import reset_demo
    reset_demo.save()
    print(f"\nPhase 3 build done in {time.time() - started:.0f}s. Send each teammate their new zip from dist/.")


if __name__ == "__main__":
    main()
