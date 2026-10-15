"""
Source database generator, version 2 (Part B)
============================================
Builds five autonomous SQLite databases that stand in for five agencies which
have never coordinated on a schema, plus the evidence Part B needs.

Part A's commitments still hold:

1. No two sources name the registration mark the same way, and none uses a name
   the schema matcher has been told about in advance.
       rto        vehicle_register.registration_mark   DL-3-CAB-1234
       insurance  motor_policy.insured_vehicle_no      DL 3 CAB 1234
       police     theft_and_scrap_register.plate_marking  DL3CAB1234
       camera     anpr_read.observed_mark               DL3CAB1234 (as read)
       mot        compliance_report.subject_mark
2. Coverage is ragged; absence of a row is evidence, not an error.
3. Insurance is a dated history with gaps.
4. mot.db is the reporting sink.

Part B adds context and noise:

* make, model and colour, each in the agency's own vocabulary;
* a rendered image for every camera read, whose real OCR output *is* the
  recorded plate (so the noise is what an OCR engine actually does);
* the camera's own make/model/colour classifier, with realistic confusions;
* deliberately injected anomalies -- near-twin plates, mistyped agency plates,
  name and description variants, inverted dates, duplicates, cloned plates,
  repainted vehicles, junk reads -- each recorded in ground_truth.json, which
  stays on the mediator and is used only to evaluate.
"""
from __future__ import annotations

import json
import os
import random
import string
from datetime import date, datetime, timedelta

from faker import Faker
from sqlalchemy import Boolean, Column, Date, DateTime, Float, Integer, String, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

import catalog
from matching import plate_text

RTOBase = declarative_base()
InsuranceBase = declarative_base()
PoliceBase = declarative_base()
CameraBase = declarative_base()
MoTBase = declarative_base()


# ======================================================================
# Schemas -- deliberately divergent vocabulary across the five agencies
# ======================================================================

class VehicleRegister(RTOBase):
    """Regional Transport Office register of registered vehicles."""
    __tablename__ = "vehicle_register"
    registration_mark = Column(String, primary_key=True)    # DL-3-CAB-1234
    holder_name = Column(String)
    body_type = Column(String)
    first_reg_on = Column(Date)
    frame_serial = Column(String, unique=True)
    fuel = Column(String)
    maker = Column(String)                                  # MARUTI SUZUKI
    model_name = Column(String)                             # SWIFT VXI
    body_colour = Column(String)                            # PEARL ARCTIC WHITE


class MotorPolicy(InsuranceBase):
    """Insurer consortium policy ledger. One row per policy, not per vehicle."""
    __tablename__ = "motor_policy"
    policy_ref = Column(String, primary_key=True)
    insured_vehicle_no = Column(String, index=True)         # DL 3 CAB 1234
    underwriter = Column(String)
    cover_from = Column(Date)
    cover_upto = Column(Date)
    policy_state = Column(String)
    cover_kind = Column(String)
    insured_name = Column(String)
    vehicle_desc = Column(String)                           # MARUTI SWIFT VXI
    chassis_no = Column(String, nullable=True)


class TheftAndScrapRegister(PoliceBase):
    """Police register. Only vehicles with something to report appear here."""
    __tablename__ = "theft_and_scrap_register"
    plate_marking = Column(String, primary_key=True)        # DL3CAB1234
    reported_stolen = Column(Boolean)
    case_ref = Column(String, nullable=True)
    recovered_on = Column(Date, nullable=True)
    shredded = Column(Boolean)
    shred_cert = Column(String, nullable=True)
    last_amended = Column(DateTime)
    vehicle_desc = Column(String, nullable=True)
    vehicle_colour = Column(String, nullable=True)


class AnprRead(CameraBase):
    """Roadside automatic number plate recognition reads."""
    __tablename__ = "anpr_read"
    read_id = Column(Integer, primary_key=True, autoincrement=True)
    observed_mark = Column(String, index=True)              # recorded plate (may be cleansed)
    gantry_location = Column(String)
    observed_on = Column(DateTime)
    read_score = Column(Float)
    frame_ref = Column(String)                              # frames/R000123.jpg
    ocr_text = Column(String)                               # raw OCR output, never edited
    ocr_passes = Column(String)                             # JSON: four enhancement passes
    seen_colour = Column(String)
    seen_make = Column(String)
    seen_model = Column(String)
    seen_type = Column(String)
    cleanse_status = Column(String, nullable=True)


class ComplianceReport(MoTBase):
    """Ministry of Transportation sink. Findings raised against vehicles."""
    __tablename__ = "compliance_report"
    report_ref = Column(String, primary_key=True)
    subject_mark = Column(String, index=True)
    finding = Column(String)
    severity = Column(String)
    decision_confidence = Column(Float)
    evidence_json = Column(String)
    raised_on = Column(DateTime)
    triggering_read = Column(Integer, nullable=True)


DB_FILES = {
    "rto.db": (RTOBase, "rto"),
    "insurance.db": (InsuranceBase, "insurance"),
    "police.db": (PoliceBase, "police"),
    "camera.db": (CameraBase, "camera"),
    "mot.db": (MoTBase, "mot"),
}


def _fresh_sessions(db_dir="."):
    sessions = {}
    for filename, (base, label) in DB_FILES.items():
        path = os.path.join(db_dir, filename)
        if os.path.exists(path):
            os.remove(path)
        engine = create_engine(f"sqlite:///{path}")
        base.metadata.create_all(engine)
        sessions[label] = sessionmaker(bind=engine)()
    return sessions


# ======================================================================
# Reference data
# ======================================================================

STATE_WEIGHTS = {"DL": 0.40, "HR": 0.12, "UP": 0.12, "MH": 0.07, "KA": 0.06, "RJ": 0.06,
                 "PB": 0.05, "TN": 0.04, "WB": 0.04, "GJ": 0.04}
SERIES_LETTERS = "ABCDEFGHJKLMNPRSTUVWXYZ"   # I and O are not issued in series

GANTRIES = {
    "NH-48 Gurugram toll plaza": (28.4595, 77.0266),
    "Ring Road Lajpat Nagar gantry": (28.5677, 77.2433),
    "Outer Ring Road Mayapuri": (28.6366, 77.1283),
    "NH-24 Ghaziabad border": (28.6280, 77.3277),
    "DND Flyway Sector 15": (28.5722, 77.2909),
    "Airport Express T3 approach": (28.5562, 77.1000),
    "Yamuna Expressway km 42": (28.3670, 77.5410),
    "Noida Sector 62 junction": (28.6270, 77.3650),
    "Mumbai WEH Andheri": (19.1136, 72.8697),
    "Bengaluru Electronic City": (12.8452, 77.6602),
    "Jaipur Ajmer Road": (26.8900, 75.7400),
}
NCR_GANTRIES = list(GANTRIES)[:8]
HOME_GANTRY = {"MH": "Mumbai WEH Andheri", "KA": "Bengaluru Electronic City",
               "RJ": "Jaipur Ajmer Road"}

UNDERWRITERS = ["SecureDrive General", "AutoGuard Ltd", "SafeJourney Assurance",
                "National Vehicle Insurers", "Bharat Motor Cover"]
COVER_KINDS = ["Comprehensive", "Third party only", "Third party fire and theft"]
# Measured on the first build: only poor and bad captures produce misreads
# (about 13% and 38% single-pass), so this mix gives roughly 8% noisy reads,
# in line with a real roadside ANPR network.
QUALITY_MIX = {"good": 0.40, "fair": 0.25, "poor": 0.22, "bad": 0.13}

# Same-class glyph pairs a camera confuses: two real plates differing only by
# one of these are the hardest case for any string measure.
TWIN_LETTERS = [("B", "E"), ("O", "Q"), ("C", "G"), ("E", "F"), ("P", "R"), ("U", "V"),
                ("M", "N"), ("D", "O"), ("H", "N"), ("K", "X")]
TWIN_DIGITS = [("3", "8"), ("1", "7"), ("5", "6"), ("6", "8"), ("0", "8"), ("2", "7"), ("4", "9")]

WMI = {"Maruti Suzuki": "MA3", "Hyundai": "MAL", "Tata": "MAT", "Mahindra": "MA1",
       "Honda": "MAK", "Toyota": "MBJ", "Kia": "MZB", "Hero": "MBL", "TVS": "MD6",
       "Bajaj": "MD2", "Royal Enfield": "ME3", "Ashok Leyland": "MB1", "Eicher": "MC2"}

KEYBOARD = {
    "Q": "WA", "W": "QES", "E": "WRD", "R": "ETF", "T": "RYG", "Y": "TUH", "U": "YIJ",
    "I": "UOK", "O": "IPL", "P": "OL", "A": "QSZ", "S": "ADWX", "D": "SFEC", "F": "DGRV",
    "G": "FHTB", "H": "GJYN", "J": "HKUM", "K": "JLI", "L": "KO", "Z": "AX", "X": "ZCS",
    "C": "XVD", "V": "CBF", "B": "VNG", "N": "BMH", "M": "NJ",
    "1": "2Q", "2": "13W", "3": "24E", "4": "35R", "5": "46T", "6": "57Y", "7": "68U",
    "8": "79I", "9": "80O", "0": "9P",
}


# ======================================================================
# Small generators
# ======================================================================

def _weighted(rng, mix):
    keys, weights = zip(*mix.items())
    return rng.choices(keys, weights=weights, k=1)[0]


def _mint_plate(rng, used):
    while True:
        state = _weighted(rng, STATE_WEIGHTS)
        mark = "{}{}{}{:04d}".format(
            state,
            rng.choice([str(rng.randint(1, 9)), f"{rng.randint(1, 99):02d}"]),
            "".join(rng.choices(SERIES_LETTERS, k=rng.choice([1, 2, 2, 3]))),
            rng.randint(1, 9999))
        if mark not in used and plate_text.is_valid(mark):
            used.add(mark)
            return mark


def _twin_of(rng, mark, used):
    """A different, valid plate one same-class lookalike away from `mark`."""
    positions = list(range(len(mark)))
    rng.shuffle(positions)
    for i in positions:
        ch = mark[i]
        pairs = TWIN_DIGITS if ch.isdigit() else TWIN_LETTERS
        options = [b if a == ch else a for a, b in pairs if ch in (a, b)]
        rng.shuffle(options)
        for o in options:
            cand = mark[:i] + o + mark[i + 1:]
            if cand not in used and plate_text.is_valid(cand):
                used.add(cand)
                return cand
    return None


def _pick_model(rng, exclude_make=None, exclude_model=None):
    body = _weighted(rng, catalog.BODY_MIX)
    options = [m for m in catalog.MODELS if m[2] == body and m[1] != exclude_model
               and m[0] != exclude_make]
    if not options:
        options = [m for m in catalog.MODELS if m[1] != exclude_model]
    return rng.choice(options)


def _pick_colour(rng, body, exclude=None):
    mix = dict(catalog.COLOUR_MIX)
    if body == "Bus":
        mix = {"YELLOW": 0.6, "WHITE": 0.3, "BLUE": 0.1}
    if exclude:
        mix.pop(exclude, None)
    fam = _weighted(rng, mix)
    return fam, rng.choice(catalog.COLOURS[fam])


def _chassis(rng, make):
    return WMI.get(make, "MA0") + "".join(rng.choices(string.ascii_uppercase + string.digits, k=14))


def _fuel(rng, body):
    if body == "Motorcycle":
        return rng.choice(["Petrol", "Petrol", "Petrol", "Electric"])
    if body in ("Bus", "Goods carrier"):
        return rng.choice(["Diesel", "Diesel", "CNG"])
    return rng.choice(["Petrol", "Petrol", "Diesel", "CNG", "Electric", "Hybrid"])


def _name_variant(rng, name):
    """How a back-office clerk might write the same person's name."""
    parts = name.split()
    kind = rng.choice(["initial", "reorder", "translit", "translit", "typo"])
    if kind == "initial" and len(parts) >= 2:
        return f"{parts[0][0]}. {' '.join(parts[1:])}", kind
    if kind == "reorder" and len(parts) >= 2:
        return f"{parts[-1]} {' '.join(parts[:-1])}", kind
    if kind == "translit":
        rules = [("v", "w"), ("w", "v"), ("ee", "i"), ("i", "ee"), ("oo", "u"), ("sh", "s"),
                 ("th", "t"), ("bh", "b"), ("a", "aa"), ("tt", "t"), ("ph", "f")]
        rng.shuffle(rules)
        low = name
        for a, b in rules:
            idx = low.lower().find(a)
            if idx > 0:
                seg = low[idx:idx + len(a)]
                rep = b.upper() if seg.isupper() else b
                return low[:idx] + rep + low[idx + len(a):], kind
    # typo: swap two adjacent letters inside a word
    i = rng.randrange(1, max(2, len(name) - 2))
    if name[i].isalpha() and name[i + 1].isalpha():
        return name[:i] + name[i + 1] + name[i] + name[i + 2:], "typo"
    return name[:i] + name[i + 1:], "typo"


def _typo_plate(rng, mark, avoid):
    """A data-entry error on a canonical mark (never another real plate)."""
    for _ in range(30):
        kind = rng.choice(["swap", "drop", "double", "neighbour"])
        i = rng.randrange(len(mark) - 1)
        if kind == "swap":
            cand = mark[:i] + mark[i + 1] + mark[i] + mark[i + 2:]
        elif kind == "drop":
            cand = mark[:i] + mark[i + 1:]
        elif kind == "double":
            cand = mark[:i] + mark[i] + mark[i:]
        else:
            ch = mark[i]
            cand = mark[:i] + rng.choice(KEYBOARD.get(ch, ch)) + mark[i + 1:]
        if cand != mark and cand not in avoid:
            return cand, kind
    return None, None


def _spaced_like(typed, original):
    """Lay a mistyped mark out in the insurer's spaced style.

    A clerk who drops or doubles a character still types the spaces, so the
    record should not also look like a format anomaly. Group lengths follow
    the original mark, with the series absorbing any length change.
    """
    parts = plate_text.parse(typed)
    if parts:
        return " ".join(parts)
    orig = plate_text.parse(original)
    if not orig:
        return typed
    a, b, d = len(orig[0]), len(orig[1]), len(orig[3])
    c = len(typed) - a - b - d
    if c < 1:
        return typed
    return " ".join([typed[:a], typed[a:a + b], typed[a + b:a + b + c], typed[a + b + c:]])


def _insurer_desc(rng, make, model, trim):
    styles = [
        lambda: f"{make.upper()} {model.upper()} {trim.upper()}",
        lambda: f"{make.split()[0].upper()} {model.upper()} {trim.upper()}",
        lambda: f"{model} ({make.split()[0]})",
        lambda: f"{make} {model}",
        lambda: f"{model.upper()} {trim}",
    ]
    return rng.choice(styles)()


def _gantry_for(rng, mark):
    home = HOME_GANTRY.get(mark[:2])
    if home and rng.random() < 0.35:
        return home
    return rng.choice(NCR_GANTRIES)


def _camera_classifier(rng, true_make, true_model, true_body, true_colour):
    """What the roadside camera's vehicle classifier reports."""
    seen_colour = _weighted(rng, catalog.CAMERA_COLOUR_CONFUSION[true_colour])
    outcome = _weighted(rng, catalog.CAMERA_MODEL_ERRORS)
    entry = catalog.model_entry(true_model)
    if outcome == "correct":
        make, model = true_make, true_model
    elif outcome == "sibling" and entry and entry[4]:
        model = rng.choice(entry[4])
        sib = catalog.model_entry(model)
        make = sib[0] if sib else true_make
    elif outcome == "same_make" and len(catalog.models_of(true_make)) > 1:
        model = rng.choice([m for m in catalog.models_of(true_make) if m != true_model])
        make = true_make
    elif outcome == "other_make":
        other = rng.choice([m for m in catalog.MODELS if m[0] != true_make and m[2] == true_body]
                           or catalog.MODELS)
        make, model = other[0], other[1]
    else:
        make, model = "UNKNOWN", "UNKNOWN"
    seen_type = true_body if rng.random() < catalog.CAMERA_TYPE_ACCURACY else "UNKNOWN"
    return seen_colour, make, model, seen_type


# ======================================================================
# Fleet
# ======================================================================

def _build_fleet(rng, fake, num_vehicles, n_twins):
    used = set()
    base = [_mint_plate(rng, used) for _ in range(num_vehicles - n_twins)]
    fleet = {}
    for mark in base:
        make, model, body, trims, _ = _pick_model(rng)
        fam, paint = _pick_colour(rng, body)
        fleet[mark] = {"plate": mark, "make": make, "model": model, "trim": rng.choice(trims),
                       "body_type": body, "colour": fam, "paint": paint,
                       "owner": fake.name(), "chassis": _chassis(rng, make),
                       "fuel": _fuel(rng, body), "twin_of": None}
    twins = []
    for mark in rng.sample(base, n_twins):
        twin = _twin_of(rng, mark, used)
        if not twin:
            continue
        a = fleet[mark]
        make, model, body, trims, _ = _pick_model(rng, exclude_make=a["make"], exclude_model=a["model"])
        if rng.random() < 0.35:
            # same colour: only the make and model can tell the two apart
            fam, paint = a["colour"], rng.choice(catalog.COLOURS[a["colour"]])
        else:
            fam, paint = _pick_colour(rng, body, exclude=a["colour"])
        fleet[twin] = {"plate": twin, "make": make, "model": model, "trim": rng.choice(trims),
                       "body_type": body, "colour": fam, "paint": paint,
                       "owner": fake.name(), "chassis": _chassis(rng, make),
                       "fuel": _fuel(rng, body), "twin_of": mark}
        a["twin_of"] = twin
        twins.append([mark, twin])
    return fleet, twins


# ======================================================================
# Camera reads: render, OCR, classify
# ======================================================================

def _ocr_jobs(jobs, frames_dir, workers):
    """Render and OCR each job; returns {job_id: result}. Parallel when possible."""
    from matching import ocr_batch
    return ocr_batch.run(jobs, frames_dir, workers)


def generate(num_vehicles=1000, db_dir=".", frames_dir=None, seed=20251014,
             n_twins=30, n_clones=6, n_repaints=5, n_junk=20, workers=2):
    rng = random.Random(seed)
    fake = Faker("en_IN")
    Faker.seed(seed)
    frames_dir = frames_dir or os.path.join(db_dir, "frames")
    os.makedirs(frames_dir, exist_ok=True)
    for f in os.listdir(frames_dir):
        if f.endswith(".jpg"):
            os.remove(os.path.join(frames_dir, f))

    s = _fresh_sessions(db_dir)
    today = date.today()
    fleet, twins = _build_fleet(rng, fake, num_vehicles, n_twins)
    marks = sorted(fleet)
    twin_marks = {m for pair in twins for m in pair}

    # ---- coverage ----
    others = [m for m in marks if m not in twin_marks]
    unregistered = set(rng.sample(others, int(num_vehicles * 0.04)))
    registered = [m for m in marks if m not in unregistered]
    for m in marks:
        fleet[m]["registered"] = m not in unregistered
    ever_insured = set(rng.sample(marks, int(num_vehicles * 0.82)))

    gt = {"seed": seed, "vehicles": {}, "reads": {}, "insurance": {}, "police": {},
          "twins": twins, "clones": [], "repaints": [], "junk_reads": []}

    # ---- repainted and cloned vehicles ----
    reg_plain = [m for m in registered if m not in twin_marks]
    repainted = rng.sample(reg_plain, n_repaints)
    for m in repainted:
        v = fleet[m]
        new_fam, new_paint = _pick_colour(rng, v["body_type"], exclude=v["colour"])
        v["registered_colour"], v["registered_paint"] = v["colour"], v["paint"]
        v["colour"], v["paint"] = new_fam, new_paint          # what the road sees now
        gt["repaints"].append({"plate": m, "rto_colour": v["registered_colour"], "true_colour": new_fam})
    cloned = rng.sample([m for m in reg_plain if m not in repainted], n_clones)

    for m in marks:
        v = fleet[m]
        gt["vehicles"][m] = {k: v[k] for k in ("make", "model", "trim", "body_type", "colour",
                                                "owner", "chassis", "twin_of")}
        gt["vehicles"][m]["registered"] = m not in unregistered
        gt["vehicles"][m]["rto_colour"] = v.get("registered_colour", v["colour"])

    # ---- 1. RTO register ----
    for m in registered:
        v = fleet[m]
        s["rto"].add(VehicleRegister(
            registration_mark=plate_text.format_as(m, "hyphenated"),
            holder_name=v["owner"],
            body_type=v["body_type"],
            first_reg_on=fake.date_between(start_date="-14y", end_date="-30d"),
            frame_serial=v["chassis"],
            fuel=v["fuel"],
            maker=v["make"].upper(),
            model_name=f"{v['model'].upper()} {v['trim'].upper()}",
            body_colour=v.get("registered_paint", v["paint"]).upper(),
        ))

    # ---- 2. Insurance ledger ----
    all_plates = set(marks)
    policy_seq = 0
    stats_ins = {"typo": 0, "lowercase": 0, "inverted_dates": 0, "duplicate": 0,
                 "name_variant": 0, "desc_conflict": 0, "missing_chassis": 0}
    for m in marks:
        if m not in ever_insured:
            continue
        v = fleet[m]
        currently_covered = rng.random() < 0.66
        cursor = today - timedelta(days=rng.randint(30, 340) if currently_covered
                                   else rng.randint(500, 2200))
        name = v["owner"]
        name_kind = None
        if rng.random() < 0.15:
            name, name_kind = _name_variant(rng, v["owner"])
        desc = _insurer_desc(rng, v["make"], v["model"], v["trim"])
        desc_conflict = None
        if rng.random() < 0.02:
            other = _pick_model(rng, exclude_model=v["model"])
            desc = _insurer_desc(rng, other[0], other[1], other[3][0])
            desc_conflict = f"{other[0]} {other[1]}"
        chassis = v["chassis"] if rng.random() < 0.85 else None
        for _ in range(rng.randint(1, 3)):
            cover_from = cursor
            cover_upto = cover_from + timedelta(days=rng.choice([365, 365, 730]))
            expired = cover_upto < today
            policy_seq += 1
            ref = f"POL-{policy_seq:08d}"
            anomalies = []
            plate_stored = plate_text.format_as(m, "spaced")
            if rng.random() < 0.03:
                typo, kind = _typo_plate(rng, m, all_plates)
                if typo:
                    plate_stored = _spaced_like(typo, m)
                    anomalies.append({"anomaly": "typo", "kind": kind, "true_plate": m})
                    stats_ins["typo"] += 1
            if rng.random() < 0.20:
                plate_stored = plate_stored.lower()
                anomalies.append({"anomaly": "lowercase"})
                stats_ins["lowercase"] += 1
            c_from, c_upto = cover_from, cover_upto
            if rng.random() < 0.015:
                c_from, c_upto = cover_upto, cover_from
                anomalies.append({"anomaly": "inverted_dates"})
                stats_ins["inverted_dates"] += 1
            if name_kind:
                anomalies.append({"anomaly": "name_variant", "kind": name_kind, "true_name": v["owner"]})
                stats_ins["name_variant"] += 1
            if desc_conflict:
                anomalies.append({"anomaly": "desc_conflict", "claimed": desc_conflict,
                                  "true_model": f"{v['make']} {v['model']}"})
                stats_ins["desc_conflict"] += 1
            if chassis is None:
                stats_ins["missing_chassis"] += 1
            row = dict(policy_ref=ref, insured_vehicle_no=plate_stored,
                       underwriter=rng.choice(UNDERWRITERS), cover_from=c_from, cover_upto=c_upto,
                       policy_state=("Active" if (not expired or rng.random() < 0.3)
                                     else rng.choice(["Lapsed", "Expired"])),
                       cover_kind=rng.choice(COVER_KINDS), insured_name=name,
                       vehicle_desc=desc, chassis_no=chassis)
            s["insurance"].add(MotorPolicy(**row))
            if anomalies:
                gt["insurance"][ref] = anomalies
            if rng.random() < 0.01:
                policy_seq += 1
                dup = dict(row, policy_ref=f"POL-{policy_seq:08d}")
                s["insurance"].add(MotorPolicy(**dup))
                gt["insurance"][dup["policy_ref"]] = [{"anomaly": "duplicate", "duplicate_of": ref}]
                stats_ins["duplicate"] += 1
            cursor = cover_upto + timedelta(days=rng.choice([0, 0, 0, 15, 60, 200]))
            if cursor > today:
                break

    # ---- 3. Police register ----
    stolen = set(rng.sample(marks, int(num_vehicles * 0.045)))
    scrapped = set(rng.sample(marks, int(num_vehicles * 0.03)))
    on_register = sorted(stolen | scrapped | set(rng.sample(marks, int(num_vehicles * 0.12))))
    police_keys = set()
    police_typos = 0
    for m in on_register:
        v = fleet[m]
        is_stolen, is_scrapped = m in stolen, m in scrapped
        recovered = (fake.date_between(start_date="-1y", end_date="-10d")
                     if is_stolen and rng.random() < 0.33 else None)
        key = m
        if rng.random() < 0.03:
            typo, kind = _typo_plate(rng, m, all_plates | police_keys | set(on_register))
            if typo:
                key = typo
                gt["police"][typo] = [{"anomaly": "typo", "kind": kind, "true_plate": m}]
                police_typos += 1
        police_keys.add(key)
        s["police"].add(TheftAndScrapRegister(
            plate_marking=key,
            reported_stolen=is_stolen,
            case_ref=f"FIR/{rng.randint(2019, 2026)}/{rng.randint(1000, 9999)}" if is_stolen else None,
            recovered_on=recovered,
            shredded=is_scrapped,
            shred_cert=f"CoD-{rng.randint(100000, 999999)}" if is_scrapped else None,
            last_amended=fake.date_time_between(start_date="-3y", end_date="now"),
            vehicle_desc=f"{v['model']} ({v['make'].split()[0].lower()})" if rng.random() < 0.9 else None,
            vehicle_colour=v["colour"].lower() if rng.random() < 0.9 else None,
        ))

    # ---- 4. Camera reads: plan every read first, then render + OCR in bulk ----
    plans = []
    for m in marks:
        v = fleet[m]
        for _ in range(rng.randint(1, 3)):
            plans.append({"true_plate": m, "kind": "genuine", "vehicle": v,
                          "when": fake.date_time_between(start_date="-400d", end_date="now"),
                          "gantry": _gantry_for(rng, m)})
    for m in cloned:
        v = fleet[m]
        cmake, cmodel, cbody, ctrims, _ = _pick_model(rng, exclude_make=v["make"], exclude_model=v["model"])
        cfam, _ = _pick_colour(rng, cbody, exclude=v["colour"])
        clone = {"make": cmake, "model": cmodel, "body_type": cbody, "colour": cfam}
        genuine = [p for p in plans if p["true_plate"] == m]
        anchor = genuine[0]
        far = [g for g in GANTRIES if g not in NCR_GANTRIES]
        for j in range(2):
            when = anchor["when"] + timedelta(minutes=rng.randint(20, 110)) if j == 0 \
                else fake.date_time_between(start_date="-200d", end_date="now")
            plans.append({"true_plate": m, "kind": "clone", "vehicle": clone, "when": when,
                          "gantry": rng.choice(far) if j == 0 else rng.choice(NCR_GANTRIES)})
        gt["clones"].append({"plate": m, "clone": clone})
    for _ in range(n_junk):
        junk = rng.choice(["TAXI", "IND", "DL3C", "POLICE", "ON DUTY", "HSRP",
                           "".join(rng.choices(string.ascii_uppercase + string.digits, k=rng.randint(4, 6)))])
        plans.append({"true_plate": None, "kind": "junk", "text": junk, "vehicle": None,
                      "when": fake.date_time_between(start_date="-400d", end_date="now"),
                      "gantry": rng.choice(NCR_GANTRIES)})
    plans.sort(key=lambda p: p["when"])

    jobs = []
    for i, p in enumerate(plans, start=1):
        p["read_id"] = i
        p["quality"] = _weighted(rng, QUALITY_MIX)
        jobs.append({"id": i, "text": p["true_plate"] or p["text"], "quality": p["quality"],
                     "seed": seed * 7 + i, "frame": f"R{i:06d}.jpg"})
    ocr_results = _ocr_jobs(jobs, frames_dir, workers)

    corrupted = 0
    for p in plans:
        r = ocr_results[p["read_id"]]
        observed = plate_text.normalise(r["text"]) or ""
        if observed and rng.random() < 0.06:
            observed = f"  {observed} "                  # a gantry firmware quirk
        if p["vehicle"] is not None:
            v = p["vehicle"]
            colour, make, model, vtype = _camera_classifier(
                rng, v["make"], v["model"], v["body_type"], v["colour"])
        else:
            colour, make, model, vtype = "UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN"
        corrupted += int(bool(p["true_plate"]) and plate_text.normalise(r["text"]) != p["true_plate"])
        s["camera"].add(AnprRead(
            read_id=p["read_id"], observed_mark=observed, gantry_location=p["gantry"],
            observed_on=p["when"], read_score=round(r["confidence"], 3),
            frame_ref=f"frames/{r['frame']}", ocr_text=r["text"],
            ocr_passes=json.dumps(r["passes"]), seen_colour=colour, seen_make=make,
            seen_model=model, seen_type=vtype, cleanse_status="as_recorded"))
        gt["reads"][str(p["read_id"])] = {"true_plate": p["true_plate"], "kind": p["kind"],
                                          "quality": p["quality"]}
        if p["kind"] == "junk":
            gt["junk_reads"].append(p["read_id"])

    # ---- 5. MoT sink: a few historical findings ----
    for i, m in enumerate(rng.sample(registered, 20), start=1):
        s["mot"].add(ComplianceReport(
            report_ref=f"MOT-2026-{i:05d}", subject_mark=m, finding="UNINSURED",
            severity="MEDIUM", decision_confidence=1.0,
            evidence_json=json.dumps({"seeded": True, "note": "historical backlog entry"}),
            raised_on=fake.date_time_between(start_date="-180d", end_date="-30d"),
            triggering_read=None))

    for session in s.values():
        session.commit()
        session.close()

    stats = {
        "vehicles": len(marks), "registered": len(registered), "unregistered": len(unregistered),
        "near_twin_pairs": len(twins), "policies": policy_seq, "police_rows": len(on_register),
        "camera_reads": len(plans), "ocr_misreads": corrupted, "clones": len(cloned),
        "repaints": len(repainted), "junk_reads": n_junk, "police_plate_typos": police_typos,
        **{f"insurance_{k}": v for k, v in stats_ins.items()},
    }
    gt["stats"] = stats
    with open(os.path.join(db_dir, "ground_truth.json"), "w") as fh:
        json.dump(gt, fh, indent=1, default=str)
    return stats, fleet


# ======================================================================
# Labelled captures for training and evaluating the matcher
# ======================================================================

JUNK_SIGNS = ["TAXI", "IND", "POLICE", "ON DUTY", "HSRP", "ON TEST", "SCHOOL BUS", "AMBULANCE"]


def _junk_text(rng) -> str:
    """Something a plate reader reads that is not a registration plate."""
    kind = rng.random()
    if kind < 0.45:
        return rng.choice(JUNK_SIGNS)
    if kind < 0.70:
        # a partial plate: the frame cut it off
        state = _weighted(rng, STATE_WEIGHTS)
        return f"{state}{rng.randint(1, 20)}{rng.choice(SERIES_LETTERS)}"
    if kind < 0.85:
        # plate-shaped, but no Indian state issues it
        bad = rng.choice(["XX", "ZZ", "QQ", "AA", "IN", "BH"])
        return f"{bad}{rng.randint(1, 99):02d}{''.join(rng.choices(SERIES_LETTERS, k=2))}{rng.randint(1, 9999):04d}"
    return "".join(rng.choices(string.ascii_uppercase + string.digits, k=rng.randint(4, 7)))


def _fleet_neighbour(rng, mark, used):
    """The next vehicles of a fleet: same series, a nearby number."""
    parts = plate_text.parse(mark)
    if not parts:
        return None
    state, district, series, number = parts
    for _ in range(20):
        n = int(number) + rng.choice([-1, 1]) * rng.randint(1, 9)
        if 1 <= n <= 9999:
            cand = f"{state}{district}{series}{n:04d}"
            if cand not in used and plate_text.is_valid(cand):
                return cand
    return None


def generate_match_dataset(fleet, n_reads=4000, seed=99, workers=2, frames_dir=None,
                           unregistered_share=0.15, twin_share=0.15, near_miss_share=0.6,
                           fleet_share=0.35, junk_share=0.03):
    """
    Captures that never enter an agency database. Each knows its true vehicle,
    so the matcher can be trained on one set of vehicles and tested on another.
    Vehicles with a near-twin plate are over-sampled (`twin_share`), because
    they are where plate evidence alone runs out.

    Unregistered vehicles come in three kinds, because each fails a matcher in
    a different way:

    - a plate far from every registered one;
    - a near miss: one or two edits from a registered plate, on any vehicle;
    - a fleet neighbour (`fleet_share` of the near misses): the same series and
      a nearby number, on the same model and usually the same colour, as a
      company's or a taxi operator's vehicles are. The camera's view agrees
      with the registered neighbour, so only the plate can separate them.

    A few captures (`junk_share`) read something that is not a plate at all:
    TAXI, POLICE, a plate cut off by the frame, a plate no state issues.
    """
    rng = random.Random(seed)
    used = set(fleet)
    plates = sorted(fleet)
    twin_plates = sorted(m for m in plates if fleet[m].get("twin_of"))
    quality_mix = {"good": 0.25, "fair": 0.25, "poor": 0.30, "bad": 0.20}
    items, jobs = [], []
    for i in range(1, n_reads + 1):
        kind, text = "registered", None
        r = rng.random()
        if r < junk_share:
            kind = "junk"
            text = _junk_text(rng)
            m = plate_text.normalise(text) or text
            make, model, body, _trims, _ = _pick_model(rng)
            fam, _ = _pick_colour(rng, body)
            v = {"make": make, "model": model, "body_type": body, "colour": fam}
            registered = False
        elif r < junk_share + unregistered_share:
            kind, m, v = "unregistered", None, None
            if rng.random() < near_miss_share:
                if rng.random() < fleet_share:
                    near = rng.choice(plates)
                    m = _fleet_neighbour(rng, near, used)
                    if m:
                        kind = "fleet_neighbour"
                        n = fleet[near]
                        v = {"make": n["make"], "model": n["model"], "body_type": n["body_type"],
                             "colour": n["colour"] if rng.random() < 0.7 else _pick_colour(rng, n["body_type"])[0],
                             "near": near}
                if not m:
                    # a near miss: an unregistered plate one or two edits from a registered
                    # one, which a matcher must not attribute just because it is close
                    for _ in range(20):
                        cand, _k = _typo_plate(rng, rng.choice(plates), used)
                        if cand and plate_text.is_valid(cand) and cand not in used:
                            m, kind = cand, "near_miss"
                            break
            m = m or _mint_plate(rng, used)
            used.add(m)
            if v is None:
                make, model, body, trims, _ = _pick_model(rng)
                fam, _ = _pick_colour(rng, body)
                v = {"make": make, "model": model, "body_type": body, "colour": fam}
            registered = False
        else:
            m = rng.choice(twin_plates if (twin_plates and rng.random() < twin_share) else plates)
            v = fleet[m]
            registered = v.get("registered", True)
        q = _weighted(rng, quality_mix)
        colour, make, model, vtype = _camera_classifier(rng, v["make"], v["model"], v["body_type"], v["colour"])
        items.append({"id": i, "true_plate": m, "registered": registered, "kind": kind, "quality": q,
                      "seen_colour": colour, "seen_make": make, "seen_model": model, "seen_type": vtype,
                      **({"near": v["near"]} if v.get("near") else {})})
        jobs.append({"id": i, "text": text or m, "quality": q, "seed": seed * 13 + i,
                     "frame": None if frames_dir is None else f"M{i:06d}.jpg"})
    results = _ocr_jobs(jobs, frames_dir, workers)
    for it in items:
        r = results[it["id"]]
        it["ocr_text"] = r["text"]
        it["read_score"] = round(r["confidence"], 3)
        it["ocr_passes"] = r["passes"]
    return items


def typed_queries(fleet, n=600, seed=7):
    """A different noise process: plates typed by a person, with no image."""
    rng = random.Random(seed)
    plates = sorted(fleet)
    out = []
    for i in range(n):
        m = rng.choice(plates)
        typo, kind = _typo_plate(rng, m, set())
        if rng.random() < 0.3 and typo:
            typo, kind2 = _typo_plate(rng, typo, set())
            kind = f"{kind}+{kind2}"
        out.append({"id": i, "true_plate": m, "typed": typo or m, "kind": kind or "none"})
    return out
