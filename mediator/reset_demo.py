#!/usr/bin/env python3
"""
Put the demo data back the way it was built, after a practice run.

    python reset_demo.py           restore (stop the mediator first)
    python reset_demo.py --save    take the snapshot that restore goes back to

On this laptop, a restore:

- brings camera.db and mot.db (the sources this laptop holds) back from
  pristine/;
- clears the cleansing audit log and every review decision (cleansing.db);
- removes images inserted through the Camera Reads page (frames/U*.jpg);
- brings the local copies of rto.db, insurance.db and police.db back from
  the node bundles in dist/. They are read only when .env names no node for
  that source.

Each teammate resets their own node the same way: stop it, copy the .db
file out of their bundle zip again, and start it.
"""
from __future__ import annotations

import argparse
import glob
import os
import shutil
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PRISTINE = os.path.join(HERE, "pristine")
LOCAL = ("camera.db", "mot.db")
NODE_DBS = {"rto": "rto.db", "insurance": "insurance.db", "police": "police.db"}


def save():
    os.makedirs(PRISTINE, exist_ok=True)
    for name in LOCAL:
        shutil.copy2(os.path.join(HERE, name), os.path.join(PRISTINE, name))
        print(f"  saved {name}")
    print(f"Snapshot in {PRISTINE}. 'python reset_demo.py' goes back to it.")


def restore():
    if not all(os.path.exists(os.path.join(PRISTINE, n)) for n in LOCAL):
        sys.exit(f"No snapshot in {PRISTINE}. Take one first, on unchanged data: python reset_demo.py --save")
    for name in LOCAL:
        shutil.copy2(os.path.join(PRISTINE, name), os.path.join(HERE, name))
        print(f"  {name:<14} restored from pristine/")
    for suffix in ("", "-journal", "-wal"):
        path = os.path.join(HERE, "cleansing.db" + suffix)
        if os.path.exists(path):
            os.remove(path)
    print("  cleansing.db   cleared (audit log and review decisions)")
    uploads = glob.glob(os.path.join(HERE, "frames", "U*.jpg"))
    for path in uploads:
        os.remove(path)
    print(f"  frames/U*.jpg  {len(uploads)} uploaded image(s) removed")
    for node, db in NODE_DBS.items():
        bundle = os.path.join(HERE, "dist", f"node-{node}.zip")
        if not os.path.exists(bundle):
            print(f"  {db:<14} left as is (dist/node-{node}.zip not found)")
            continue
        with zipfile.ZipFile(bundle) as z, open(os.path.join(HERE, db), "wb") as out:
            out.write(z.read(f"node-{node}/{db}"))
        print(f"  {db:<14} restored from dist/node-{node}.zip")
    print("Done. Teammates: stop your node, copy the .db out of your bundle zip again, start it.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--save", action="store_true", help="snapshot camera.db and mot.db as the state to restore")
    args = ap.parse_args()
    save() if args.save else restore()
