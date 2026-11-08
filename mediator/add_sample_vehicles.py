"""
Register the vehicles in the team's sample plate photos, permanently.

Run once on the mediator laptop, in the mediator folder, BEFORE you send the
RTO zip to your teammate:

    python add_sample_vehicles.py

It adds the 12 vehicles of the 13 photos in Numberplate.zip to:

  - rto.db, the copy the mediator uses while RTO is not federated;
  - the rto.db inside dist/node-rto.zip, the bundle the RTO teammate unzips.

Every later copy then starts with them: a fresh unzip on the teammate's
laptop, the teammate's reset after a practice run (copy the .db out of the
zip again), and reset_demo.py on this laptop. Running it again adds nothing:
vehicles already present are skipped. The build id does not change, so the
Federation tab still shows one build.
"""
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
BUNDLE = os.path.join(HERE, "dist", "node-rto.zip")
MEMBER = "node-rto/rto.db"

# plate as printed, make, model, colour (None where the photo does not show it)
VEHICLES = [
    ("TN-87-C-5106", "HYUNDAI", "I20 ASTA", "STARRY NIGHT BLUE"),    # Plate_1711623405530_1711623405684.jpeg
    ("KA-02-MP-9657", "HONDA", "CITY", "WHITE"),                     # car-ind-number-plate.jpeg
    ("HP-01-H-5011", "MARUTI SUZUKI", None, "WHITE"),                # delhi-india-...webp, images (3).jpg
    ("MH-14-DS-7000", None, None, None),                             # images (1).jpg
    ("HR-26-DQ-5551", "HONDA", "CITY", "WHITE"),                     # images (2).jpg
    ("KA-19-EQ-0001", None, None, None),                             # images (5).jpg
    ("DL-4-CAF-4943", None, None, None),                             # number-plates-693.jpg
    ("HR-26-EP-04", "TATA", "SAFARI", "BLUE"),                       # safari-...avif (*)
    ("KA-19-EQ-1316", None, None, None),                             # images.jpg
    ("MH-02-AM-5541", None, None, None),                             # images (4).jpg
    ("23-BH-4962-B", None, None, None),                              # mumbai-...webp
    ("TN-20-CL-2278", "ROYAL ENFIELD", "CLASSIC 350", None),         # bb304ffc...jpg
]
# (*) The photo's plate has a 2-digit number, which the national plate grammar
#     does not allow, so Data Quality lists this entry for review. Keep it: the
#     highlighted option is "Keep the entry as it is".

INSERT = ("INSERT OR IGNORE INTO vehicle_register "
          "(registration_mark, maker, model_name, body_colour) VALUES (?, ?, ?, ?)")


def add(db_path):
    """Insert the vehicles that are missing; return (added, vehicles now)."""
    con = sqlite3.connect(db_path, timeout=30)
    try:
        before = con.total_changes
        con.executemany(INSERT, VEHICLES)
        con.commit()
        added = con.total_changes - before
        total = con.execute("SELECT COUNT(*) FROM vehicle_register").fetchone()[0]
    finally:
        con.close()
    return added, total


def add_to_bundle(bundle):
    """Rewrite the bundle with the vehicles in its rto.db; every other file is copied unchanged."""
    work = tempfile.mkdtemp(prefix="rto-bundle-")
    new_zip = bundle + ".tmp"
    try:
        db = os.path.join(work, "rto.db")
        with zipfile.ZipFile(bundle) as z:
            with open(db, "wb") as out:
                out.write(z.read(MEMBER))
            added, total = add(db)
            if added == 0:
                return 0, total
            with open(db, "rb") as fh:
                new_db = fh.read()
            with zipfile.ZipFile(new_zip, "w") as out:
                for info in z.infolist():
                    changed = info.filename == MEMBER
                    zi = zipfile.ZipInfo(info.filename,
                                         date_time=time.localtime()[:6] if changed else info.date_time)
                    zi.compress_type = info.compress_type
                    zi.external_attr = info.external_attr
                    zi.create_system = info.create_system
                    out.writestr(zi, new_db if changed else z.read(info.filename))
        os.replace(new_zip, bundle)
        return added, total
    finally:
        if os.path.exists(new_zip):
            os.remove(new_zip)
        shutil.rmtree(work, ignore_errors=True)


def main():
    local = os.path.join(HERE, "rto.db")
    if not os.path.exists(local) or not os.path.exists(BUNDLE):
        sys.exit("Run this in the mediator folder: rto.db and dist/node-rto.zip must both be there.")
    added, total = add(local)
    print(f"  rto.db               {added} added, {total} vehicles now")
    added, total = add_to_bundle(BUNDLE)
    print(f"  dist/node-rto.zip    {added} added, {total} vehicles now")
    unzipped = os.path.join(HERE, "dist", "node-rto", "rto.db")       # the build's unzipped copy, if present
    if os.path.exists(unzipped):
        added, total = add(unzipped)
        print(f"  dist/node-rto/rto.db {added} added, {total} vehicles now")
    print("Done. Send dist/node-rto.zip to the RTO teammate (again, if they already have the old one).")


if __name__ == "__main__":
    main()
