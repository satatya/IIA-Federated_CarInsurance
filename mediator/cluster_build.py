"""
Build the whole cluster from one generation run, then split it per machine.

Why this exists
---------------
The five agency databases are only useful together. A vehicle's registration
lives in one, its policy history in another, its sightings in a third, and the
whole point of the system is joining across them. That only works if every
machine holds data from the *same* run.

Generating locally on each laptop does not achieve that, even with a fixed
seed: Faker's output changes between library versions, so two laptops running
the same script produce different owners and dates, and -- depending on the
version -- different plates. The joins then quietly collapse toward zero and
the system reports vehicles as unregistered because the register on the other
laptop never heard of them.

So: generate once, here, and ship whole database files. Each bundle carries a
manifest with a build id derived from the data itself, and every node reports
that id on /health. The mediator's federation panel flags a mismatch.

Part B adds three products to the build: a rendered, OCR-read image for every
camera read (frames/), the ground truth of every injected anomaly
(ground_truth.json, never shipped), and a labelled capture set the matcher is
trained and evaluated on (models/).

Usage
-----
    python cluster_build.py                 # 1000 vehicles, bundles in dist/
    python cluster_build.py --vehicles 500 --workers 4
    python cluster_build.py --skip-train    # data only; train later with
                                            #   python -m matching.train
    python cluster_build.py --match-only    # re-render only the matcher's captures
    python cluster_build.py --bundles-only  # re-zip dist/ after a change to the node code
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import zipfile
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))

# Which database belongs to which agency node, and what the node is called.
NODES = {
    "rto":       {"db": "rto.db",       "table": "vehicle_register",
                  "title": "Regional Transport Office"},
    "insurance": {"db": "insurance.db", "table": "motor_policy",
                  "title": "Insurer consortium"},
    "police":    {"db": "police.db",    "table": "theft_and_scrap_register",
                  "title": "Police theft and scrap register"},
    "camera":    {"db": "camera.db",    "table": "anpr_read",
                  "title": "Roadside ANPR network"},
    "mot":       {"db": "mot.db",       "table": "compliance_report",
                  "title": "Ministry of Transport reporting sink"},
}

# Sources the mediator keeps on its own machine unless told otherwise.
DEFAULT_LOCAL = ("camera", "mot")


def _table_fingerprint(db_path: str, table: str) -> str:
    """A hash of the identifiers a table holds, so two builds can be compared."""
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        cols = [r[1] for r in con.execute(f'PRAGMA table_info("{table}")')]
        key = cols[0]
        values = [str(r[0]) for r in con.execute(
            f'SELECT "{key}" FROM "{table}" ORDER BY "{key}"')]
    finally:
        con.close()
    digest = hashlib.sha256("\n".join(values).encode()).hexdigest()
    return digest[:16]


def _row_count(db_path: str, table: str) -> int:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    finally:
        con.close()


def package_nodes(manifest, per_source, local=DEFAULT_LOCAL, dist_dir: str = "dist"):
    """One zip per remote node: node code, its database, manifest and start scripts."""
    build_id = manifest["build_id"]
    dist = os.path.join(HERE, dist_dir)
    shutil.rmtree(dist, ignore_errors=True)
    os.makedirs(dist, exist_ok=True)

    node_src = os.path.join(HERE, "node_template")
    if not os.path.isdir(node_src):
        print(f"\n  ! node_template/ not found next to cluster_build.py; "
              f"bundles will contain the database only.")

    remote = [n for n in NODES if n not in local]
    print(f"\n  local on this machine : {', '.join(local) or 'none'}")
    print(f"  shipped to teammates  : {', '.join(remote) or 'none'}\n")

    for name in remote:
        spec = NODES[name]
        out = os.path.join(dist, f"node-{name}")
        if os.path.isdir(node_src):
            shutil.copytree(node_src, out, ignore=shutil.ignore_patterns(
                "__pycache__", "venv", "*.log", "*.db", "*.db-journal"))
        else:
            os.makedirs(out, exist_ok=True)
        shutil.copy2(os.path.join(HERE, spec["db"]), os.path.join(out, spec["db"]))
        docs = os.path.join(HERE, "phase3_docs", name)
        if os.path.isdir(docs):            # Phase 3: the agency's own documents and their index
            shutil.copytree(docs, os.path.join(out, "docs"))

        node_manifest = dict(manifest)
        node_manifest["node"] = name
        node_manifest["my_source"] = per_source[name]
        with open(os.path.join(out, "manifest.json"), "w") as fh:
            json.dump(node_manifest, fh, indent=2)

        # A one-line start script with this node's name already filled in,
        # so a teammate cannot start the wrong agency by accident.
        with open(os.path.join(out, "START.bat"), "w", newline="\r\n") as fh:
            fh.write(f"""@echo off
cd /d "%~dp0"
set NODE_NAME={name}
call setup_and_run.bat
""")
        with open(os.path.join(out, "START.sh"), "w", newline="\n") as fh:
            fh.write(f"""#!/bin/bash
cd "$(dirname "$0")"
export NODE_NAME={name}
exec ./setup_and_run.sh
""")
        os.chmod(os.path.join(out, "START.sh"), 0o755)

        p3 = manifest.get("phase3") or {}
        tables = (p3.get("tables") or {}).get(name)
        with open(os.path.join(out, "WHICH-NODE.txt"), "w") as fh:
            fh.write(f"""{spec['title']}  --  node "{name}"

Database : {spec['db']}  ({per_source[name]['rows']} rows in {spec['table']})
Build id : {build_id}
""" + (f"""Phase 3  : {len(tables)} tables ({', '.join(tables)}),
           {(p3.get('documents') or {}).get(name, 0)} documents in docs/, expansion {p3.get('expansion_id')}
""" if tables else "") + f"""
Run START.bat (Windows) or ./START.sh (Mac/Linux).
Everything else is in README-NODE.md.
""")

        archive = os.path.join(dist, f"node-{name}.zip")
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            for root, _dirs, files in os.walk(out):
                for fname in files:
                    full = os.path.join(root, fname)
                    zf.write(full, os.path.relpath(full, dist))
        size = os.path.getsize(archive) / 1024
        print(f"  dist/node-{name}.zip   {per_source[name]['rows']:>6} rows   {size:>7.0f} KB")



def repackage(local=DEFAULT_LOCAL, dist_dir: str = "dist"):
    """
    Re-package the node bundles from the databases already built, for example
    after a change to the node code. The data, and so the build id, stay the
    same; refuses if any shipped table's identifiers no longer match the
    manifest (a database changed since the build).
    """
    with open(os.path.join(HERE, "manifest.json")) as fh:
        manifest = json.load(fh)
    per_source = {}
    for name, spec in NODES.items():
        path = os.path.join(HERE, spec["db"])
        per_source[name] = {"table": spec["table"], "rows": _row_count(path, spec["table"]),
                            "fingerprint": _table_fingerprint(path, spec["table"])}
        want = (manifest["sources"].get(name) or {}).get("fingerprint")
        if name not in local and want and want != per_source[name]["fingerprint"]:
            raise SystemExit(f"{spec['db']} no longer matches build {manifest['build_id']}: "
                             f"rebuild with python cluster_build.py instead")
    print(f"Re-packaging the node bundles of build {manifest['build_id']}")
    package_nodes(manifest, per_source, local, dist_dir)


def rebuild_match_dataset(match_reads: int = 4000, workers: int = 2):
    """Re-render only the matcher's labelled captures, from the fleet in ground_truth.json.

    The agency databases are untouched, so no bundle needs resending. The
    captures come out exactly as a full build would make them: same fleet, same
    seed.
    """
    sys.path.insert(0, HERE)
    import data_generator
    with open(os.path.join(HERE, "ground_truth.json")) as fh:
        fleet = json.load(fh)["vehicles"]
    models = os.path.join(HERE, "models")
    os.makedirs(models, exist_ok=True)
    print(f"Rendering {match_reads} labelled captures for the matcher from ground_truth.json")
    dataset = data_generator.generate_match_dataset(fleet, n_reads=match_reads, workers=workers)
    with open(os.path.join(models, "match_dataset.json"), "w") as fh:
        json.dump(dataset, fh)
    with open(os.path.join(models, "typed_queries.json"), "w") as fh:
        json.dump(data_generator.typed_queries(fleet), fh)
    misread = sum(1 for d in dataset if d["ocr_text"] and d["ocr_text"].replace(" ", "").upper() != d["true_plate"])
    print(f"  {len(dataset)} captures, {misread} misread by the OCR")


def build(num_vehicles: int = 1000, local=DEFAULT_LOCAL, dist_dir: str = "dist",
          match_reads: int = 4000, workers: int = 2, skip_train: bool = False):
    sys.path.insert(0, HERE)
    import data_generator

    print(f"Generating {num_vehicles} vehicles across five sources")
    print("  (every camera read is rendered and read by the OCR; this takes a few minutes)\n")
    stats, fleet = data_generator.generate(num_vehicles, db_dir=HERE, workers=workers)
    width = max(len(k) for k in stats)
    for key, value in stats.items():
        print(f"  {key.replace('_', ' '):<{width + 2}} {value}")

    models = os.path.join(HERE, "models")
    os.makedirs(models, exist_ok=True)
    print(f"\nRendering {match_reads} labelled captures for the matcher (not stored in any agency)")
    dataset = data_generator.generate_match_dataset(fleet, n_reads=match_reads, workers=workers)
    with open(os.path.join(models, "match_dataset.json"), "w") as fh:
        json.dump(dataset, fh)
    typed = data_generator.typed_queries(fleet)
    with open(os.path.join(models, "typed_queries.json"), "w") as fh:
        json.dump(typed, fh)
    misread = sum(1 for d in dataset if d["ocr_text"] and
                  d["ocr_text"].replace(" ", "").upper() != d["true_plate"])
    print(f"  {len(dataset)} captures, {misread} misread by the OCR; {len(typed)} typed queries")

    # ---- one build id over every source, so a mismatch anywhere shows up ----
    per_source = {}
    for name, spec in NODES.items():
        path = os.path.join(HERE, spec["db"])
        per_source[name] = {
            "table": spec["table"],
            "rows": _row_count(path, spec["table"]),
            "fingerprint": _table_fingerprint(path, spec["table"]),
        }
    build_id = hashlib.sha256(
        json.dumps({k: v["fingerprint"] for k, v in per_source.items()},
                   sort_keys=True).encode()).hexdigest()[:12]

    manifest = {
        "build_id": build_id,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "vehicles": num_vehicles,
        "sources": per_source,
    }
    with open(os.path.join(HERE, "manifest.json"), "w") as fh:
        json.dump(manifest, fh, indent=2)
    print(f"\n  build id  {build_id}")

    package_nodes(manifest, per_source, local, dist_dir)
    import reset_demo                          # the state a practice run can be reset to
    reset_demo.save()

    # Part A moved shipped databases aside. Part B keeps them: all-local
    # fallback mode needs them, and a source with a URL in .env never falls
    # back to its local file, so a down node cannot be masked by a stale copy.

    if not skip_train:
        try:
            from matching import train as matcher_train
        except ImportError:
            print("\n  matcher training module not present yet; run: python -m matching.train")
        else:
            print("\nTraining and evaluating the matcher")
            matcher_train.main([])

    print(f"""
Next
  1. Send each teammate their dist/node-<name>.zip
  2. They run START.bat, open a tunnel, and send you the URL
  3. Put the URLs in .env here, then restart the mediator (or POST /api/v1/sync)
""")
    return manifest


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vehicles", type=int, default=1000)
    ap.add_argument("--local", nargs="*", default=list(DEFAULT_LOCAL),
                    choices=list(NODES),
                    help="sources to keep on this machine (default: camera mot)")
    ap.add_argument("--dist", default="dist")
    ap.add_argument("--match-reads", type=int, default=4000)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--skip-train", action="store_true")
    ap.add_argument("--match-only", action="store_true",
                    help="re-render only the matcher's captures from ground_truth.json")
    ap.add_argument("--bundles-only", action="store_true",
                    help="re-package dist/ from the databases already built (same build id)")
    args = ap.parse_args()
    if args.bundles_only:
        repackage(tuple(args.local), args.dist)
    elif args.match_only:
        rebuild_match_dataset(args.match_reads, args.workers)
        if not args.skip_train:
            from matching import train as matcher_train
            matcher_train.main([])
    else:
        build(args.vehicles, tuple(args.local), args.dist, args.match_reads, args.workers,
              args.skip_train)
