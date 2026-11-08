"""
Fill the Phase 3 tables of every agency database from the existing build.

The Part A registers are read, never written. Everything new is derived from
them and from ground_truth.json, so it agrees with what Parts A and B already
show: the owner on an ownership row is the holder on the register, the FIR of
a theft is the case_ref the police register already carries, a claim is made
on a policy that really covered the loss date, a "no insurance" challan is
only issued on a day the vehicle really had no cover, and a camera challan
cites the read whose speed broke the limit.

Disagreements between agencies are injected on purpose and recorded in
gt_phase3.json (never shipped): an RTO record still "Active" for a vehicle the
police scrapped, a theft claim settled for a vehicle the cameras still see, a
challan issued to the wrong vehicle because the camera misread the plate.

The 12 vehicles of the team's sample photos are real plates. They get a
registration_detail row (office, status) and nothing else: no invented owner,
FIR, claim or challan is ever attached to a real registration number.

    python -m phase3.expand          (from the mediator folder; idempotent)
"""
from __future__ import annotations

import json
import os
import random
import sqlite3
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from matching import plate_text                       # noqa: E402
import data_generator                                 # noqa: E402

from . import lexicon as L                             # noqa: E402
from . import people as P                              # noqa: E402
from . import schema                                   # noqa: E402

SEED = 20251014 + 3
# How often an officer on the street books each offence (relative).
STREET_WEIGHT = {"PRK": 3.0, "RLJ": 1.5, "SLV": 1.5, "NHM": 2.5, "NSB": 2.0, "MOB": 1.0, "WSD": 1.0,
                 "HRN": 0.6, "TRP": 1.2, "OVL": 1.5, "NOINS": 0.35, "NOPUC": 0.5}
DBS = {"rto": "rto.db", "insurance": "insurance.db", "police": "police.db",
       "camera": "camera.db", "mot": "mot.db"}
GT_FILE = "gt_phase3.json"


# ======================================================================
# Small helpers
# ======================================================================
def _d(value) -> Optional[date]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _dt(value) -> Optional[datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    text = str(value)
    return datetime.fromisoformat(text[:19]) if len(text) > 10 else datetime.fromisoformat(text + "T00:00:00")


def _iso(value) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return value.isoformat()


def _weighted(rng, pairs):
    keys, weights = zip(*pairs)
    return rng.choices(keys, weights=weights, k=1)[0]


def _between(rng, lo: date, hi: date) -> date:
    if hi <= lo:
        return lo
    return lo + timedelta(days=rng.randint(0, (hi - lo).days))


def _at_time(rng, day: date, lo_h=6, hi_h=23) -> datetime:
    return datetime(day.year, day.month, day.day, rng.randint(lo_h, hi_h), rng.randint(0, 59),
                    rng.randint(0, 59))


def reference_date(here=HERE) -> date:
    """The day the data describes: the day the Part A build ran."""
    try:
        with open(os.path.join(here, "manifest.json")) as fh:
            return date.fromisoformat(json.load(fh)["built_at"][:10])
    except Exception:                                   # noqa: BLE001
        return date.today()


def office_of(mark: str) -> Optional[Tuple[str, str, int]]:
    """(office code, state code, district number) from a canonical plate."""
    parts = plate_text.parse(mark)
    if not parts or parts[0] == "BH" or not parts[1].isdigit():
        return None
    return f"{parts[0]}-{int(parts[1]):02d}", parts[0], int(parts[1])


def city_for(state: str, district: int) -> str:
    cities = L.STATE_CITIES.get(state) or [("New Delhi", 1.0)]
    x = (district * 7919 % 100) / 100.0
    acc = 0.0
    for city, w in cities:
        acc += w
        if x < acc:
            return city
    return cities[-1][0]


def police_plate(rng, mark: str) -> str:
    """A plate as a police clerk types it."""
    style = rng.random()
    if style < 0.45:
        return plate_text.format_as(mark, "hyphenated")
    if style < 0.75:
        return mark
    return plate_text.format_as(mark, "spaced")


def describe(rng, v: Dict, colour: Optional[str] = None, casual=False) -> str:
    colour = (colour or v["colour"]).lower()
    make = v["make"].split()[0] if casual and rng.random() < 0.5 else v["make"]
    if casual:
        return f"{colour} {make} {v['model']}"
    return f"{colour.capitalize()} {make} {v['model']} {v.get('trim', '')}".strip()


# ======================================================================
# The expansion
# ======================================================================
class Expansion:
    def __init__(self, here=HERE, seed=SEED, verbose=True):
        self.here = here
        self.rng = random.Random(seed)
        self.ref = reference_date(here)
        self.verbose = verbose
        with open(os.path.join(here, "ground_truth.json")) as fh:
            self.gt = json.load(fh)
        self.fleet = self.gt["vehicles"]
        self.con = {k: sqlite3.connect(os.path.join(here, v)) for k, v in DBS.items()}
        for c in self.con.values():
            c.row_factory = sqlite3.Row
        self.persons: Dict[str, P.Person] = {}
        self.vehicle_city: Dict[str, Tuple[str, Optional[str]]] = {}
        self.current_owner: Dict[str, str] = {}
        self.owner_history: Dict[str, List[Tuple[str, date, Optional[date]]]] = {}
        self.out = {
            "reference_date": self.ref.isoformat(), "seed": seed,
            "persons": {}, "vehicles": defaultdict(lambda: defaultdict(list)),
            "firs": {}, "claims": {}, "challans": {}, "conflicts": [], "hit_and_run": [],
        }
        self.counts = {}
        self._seq = defaultdict(int)

    # ---------------- bookkeeping ----------------
    def seq(self, name: str) -> int:
        self._seq[name] += 1
        return self._seq[name]

    def link(self, plate: str, kind: str, ref):
        self.out["vehicles"][plate][kind].append(ref)

    def person_record(self, pid: str, kind: str, ref: str):
        rec = self.out["persons"].setdefault(pid, {"name": self.persons[pid].name, "records": {}})
        rec["records"].setdefault(kind, [])
        if ref not in rec["records"][kind]:
            rec["records"][kind].append(ref)

    def conflict(self, kind: str, **detail):
        self.out["conflicts"].append({"kind": kind, **detail})

    def insert(self, db: str, table: str, rows: List[Dict]):
        if not rows:
            self.counts[f"{db}.{table}"] = 0
            return
        cols = list(rows[0].keys())
        sql = f'INSERT INTO "{table}" ({", ".join(cols)}) VALUES ({", ".join("?" * len(cols))})'
        self.con[db].executemany(sql, [tuple(r[c] for c in cols) for r in rows])
        self.counts[f"{db}.{table}"] = len(rows)

    def log(self, msg: str):
        if self.verbose:
            print(msg)

    # ---------------- legacy data ----------------
    def load_legacy(self):
        rto = self.con["rto"].execute("SELECT * FROM vehicle_register").fetchall()
        self.rto_rows = {}
        self.samples = set()
        for r in rto:
            mark = plate_text.normalise(r["registration_mark"]) or r["registration_mark"]
            self.rto_rows[mark] = dict(r)
            if r["holder_name"] is None or mark not in self.fleet:
                self.samples.add(mark)
        self.policies = defaultdict(list)          # true plate -> policy rows
        ins_gt = self.gt["insurance"]
        for r in self.con["insurance"].execute("SELECT * FROM motor_policy").fetchall():
            row = dict(r)
            true = None
            for a in ins_gt.get(row["policy_ref"], []):
                if a.get("anomaly") == "typo":
                    true = a["true_plate"]
            if true is None:
                true = plate_text.normalise(row["insured_vehicle_no"]) or ""
            row["true_plate"] = true
            lo, hi = _d(row["cover_from"]), _d(row["cover_upto"])
            row["lo"], row["hi"] = min(lo, hi), max(lo, hi)
            self.policies[true].append(row)
        self.register = {}                          # true plate -> police register row
        pol_gt = self.gt["police"]
        for r in self.con["police"].execute("SELECT * FROM theft_and_scrap_register").fetchall():
            row = dict(r)
            true = row["plate_marking"]
            for a in pol_gt.get(true, []):
                if a.get("anomaly") == "typo":
                    true = a["true_plate"]
            row["true_plate"] = true
            self.register[true] = row
        self.reads = [dict(r) for r in self.con["camera"].execute("SELECT * FROM anpr_read ORDER BY read_id")]
        for r in self.reads:
            g = self.gt["reads"].get(str(r["read_id"]), {})
            r["true_plate"], r["kind"] = g.get("true_plate"), g.get("kind")
            r["when"] = _dt(r["observed_on"])
        self.reads_of = defaultdict(list)
        for r in self.reads:
            if r["true_plate"] and r["kind"] == "genuine":
                self.reads_of[r["true_plate"]].append(r)
        self.log(f"  legacy: {len(self.rto_rows)} registered ({len(self.samples)} sample photos), "
                 f"{sum(len(v) for v in self.policies.values())} policies, {len(self.register)} police rows, "
                 f"{len(self.reads)} camera reads")

    def vehicle(self, plate: str) -> Dict:
        v = dict(self.fleet[plate])
        row = self.rto_rows.get(plate)
        v["fuel"] = (row or {}).get("fuel") or "Petrol"
        v["first_reg"] = _d((row or {}).get("first_reg_on"))
        return v

    def insured_on(self, plate: str, day: date):
        for p in self.policies.get(plate, []):
            if p["lo"] <= day <= p["hi"]:
                return p
        return None

    def owner_on(self, plate: str, day: date) -> Optional[str]:
        for pid, lo, hi in self.owner_history.get(plate, []):
            if lo <= day and (hi is None or day < hi):
                return pid
        return self.current_owner.get(plate)

    # ---------------- people ----------------
    def new_person(self, city: str, **kw) -> P.Person:
        pid = f"P{self.seq('person'):05d}"
        p = P.make_person(self.rng, pid, city, **kw)
        self.persons[pid] = p
        return p

    def make_owners(self):
        for plate in sorted(self.fleet):
            off = office_of(plate)
            city = city_for(off[1], off[2]) if off else "New Delhi"
            locality = None
            if city == "New Delhi" and off:
                zone = [loc[0] for loc in L.LOCALITIES["New Delhi"] if loc[2] == off[2]]
                locality = self.rng.choice(zone) if zone else None
            self.vehicle_city[plate] = (city, locality)
            first_reg = self.vehicle(plate)["first_reg"] or (self.ref - timedelta(days=900))
            p = self.new_person(city, name=self.fleet[plate]["owner"], locality=locality,
                                born_before=min(first_reg - timedelta(days=365 * 19), date(2005, 1, 1)))
            self.current_owner[plate] = p.pid

    # ==================================================================
    # RTO
    # ==================================================================
    def build_rto(self):
        rng = self.rng
        offices = {}
        for mark in self.rto_rows:
            off = office_of(mark)
            if off and off[0] not in offices:
                code, st, n = off
                city = city_for(st, n)
                name = (f"{L.DELHI_RTO[n]} RTO" if st == "DL" and n in L.DELHI_RTO
                        else f"{city} RTO zone {n}")
                offices[code] = {"office_code": code, "office_name": name, "city": city,
                                 "state": L.STATES.get(st, st)}
        self.insert("rto", "rto_office", sorted(offices.values(), key=lambda r: r["office_code"]))
        self.insert("rto", "financer", [{"financer_id": a, "financer_name": b, "branch_city": c}
                                        for a, b, c in L.FINANCERS])

        owners, ownership, details, hyp = {}, [], [], []
        owner_id = {}

        def owner_row(pid):
            if pid in owner_id:
                return owner_id[pid]
            p = self.persons[pid]
            oid = f"OWN-{self.seq('owner'):06d}"
            owner_id[pid] = oid
            owners[oid] = {"owner_id": oid, "full_name": p.name, "relation_type": p.relation,
                           "relative_name": p.relative, "date_of_birth": p.dob.isoformat(),
                           "gender": p.gender, "mobile_no": p.mobile, "email": p.email,
                           "permanent_address": P.rto_address(p.addr)}
            self.person_record(pid, "rto.owner", oid)
            return oid

        current_pids = list(self.current_owner.values())
        for mark in sorted(self.rto_rows):
            row = self.rto_rows[mark]
            off = office_of(mark)
            if mark in self.samples:
                details.append({"registration_mark": row["registration_mark"],
                                "office_code": off[0] if off else None, "rc_status": "Active",
                                "rc_valid_upto": None, "engine_no": None, "mfg_year": None,
                                "cubic_capacity": None, "seating_capacity": None})
                continue
            v = self.vehicle(mark)
            first_reg = v["first_reg"]
            city, locality = self.vehicle_city[mark]
            # ---- ownership history ----
            age_days = (self.ref - first_reg).days
            n_prev = _weighted(rng, [(0, 0.55), (1, 0.32), (2, 0.13)])
            if age_days < 2 * 365:
                n_prev = 0
            elif age_days < 4 * 365:
                n_prev = min(n_prev, 1)
            cuts = sorted(_between(rng, first_reg + timedelta(days=200), self.ref - timedelta(days=60))
                          for _ in range(n_prev))
            chain = []
            for _ in range(n_prev):
                if rng.random() < 0.3:
                    others = [pid for pid in current_pids if pid != self.current_owner[mark]
                              and self.persons[pid].city == city]
                    pid = rng.choice(others) if others else self.new_person(city).pid
                else:
                    pid = self.new_person(city, born_before=first_reg - timedelta(days=365 * 19)).pid
                chain.append(pid)
            chain.append(self.current_owner[mark])
            bounds = [first_reg] + cuts + [None]
            history = []
            for serial, pid in enumerate(chain, start=1):
                lo, hi = bounds[serial - 1], bounds[serial]
                ownership.append({
                    "ownership_id": self.seq("ownership"), "registration_mark": row["registration_mark"],
                    "owner_id": owner_row(pid), "owner_serial": serial, "owned_from": lo.isoformat(),
                    "owned_until": hi.isoformat() if hi else None,
                    "transfer_reason": "New registration" if serial == 1 else _weighted(rng, L.TRANSFER_REASONS)})
                history.append((pid, lo, hi))
                self.link(mark, "owners", pid)
            self.owner_history[mark] = history
            # ---- registration detail ----
            prefix = data_generator.WMI.get(v["make"], "MA0")[:2]
            details.append({
                "registration_mark": row["registration_mark"], "office_code": off[0] if off else None,
                "rc_status": "Active", "rc_valid_upto": (first_reg + timedelta(days=365 * 15)).isoformat(),
                "engine_no": f"{prefix}{v['model'][:2].upper()}{rng.randint(10, 99)}E{rng.randint(1000000, 9999999)}",
                "mfg_year": first_reg.year - (1 if first_reg.month <= 2 and rng.random() < 0.6 else 0),
                "cubic_capacity": L.ENGINE_CC.get(v["model"]), "seating_capacity": L.SEATING.get(v["body_type"])})
            # ---- hypothecation: a loan taken when an owner bought it ----
            for pid, lo, hi in history:
                if v["body_type"] == "Motorcycle" and rng.random() < 0.8:
                    continue
                if rng.random() < 0.33:
                    price = L.PRICE_LAKH.get(v["model"], 6) * 100000
                    closed = lo + timedelta(days=rng.choice([3, 4, 5]) * 365 + rng.randint(-40, 40))
                    if hi and closed > hi:
                        closed = hi - timedelta(days=rng.randint(5, 30))   # cleared before the sale
                    hyp.append({"hypothecation_id": self.seq("hyp"), "registration_mark": row["registration_mark"],
                                "financer_id": rng.choice(L.FINANCERS)[0], "agreement_date": lo.isoformat(),
                                "loan_amount": int(round(price * rng.uniform(0.55, 0.85), -3)),
                                "closed_on": closed.isoformat() if closed < self.ref else None})
        self.rto_details = {plate_text.normalise(d["registration_mark"]) or d["registration_mark"]: d
                            for d in details}
        self.owner_id = owner_id
        self._rto = (owners, ownership, details, hyp)

    def finish_rto(self):
        """Status depends on what the police and the challans say, so it is set last."""
        owners, ownership, details, hyp = self._rto
        rng = self.rng
        pending = defaultdict(int)
        for ch in self.challans:
            if ch["challan_status"] in ("Pending", "Sent to virtual court"):
                pending[self.out["challans"][ch["challan_no"]]["true_plate"]] += 1
        for mark, d in self.rto_details.items():
            if mark in self.samples:
                continue
            reg = self.register.get(mark)
            if reg and reg["shredded"]:
                if rng.random() < 0.75:
                    d["rc_status"] = "Cancelled (scrapped)"
                else:
                    self.conflict("rto_active_but_scrapped", plate=mark, shred_cert=reg["shred_cert"])
            elif reg and reg["reported_stolen"] and not reg["recovered_on"]:
                if rng.random() < 0.7:
                    d["rc_status"] = "Theft intimated"
                else:
                    self.conflict("rto_active_but_stolen", plate=mark, fir=reg["case_ref"])
            elif pending.get(mark, 0) >= 4 and rng.random() < 0.6:
                d["rc_status"] = "Transactions blocked (pending challans)"
        self.insert("rto", "owner", list(owners.values()))
        self.insert("rto", "ownership", ownership)
        self.insert("rto", "registration_detail", details)
        self.insert("rto", "hypothecation", hyp)

    # ==================================================================
    # MoT
    # ==================================================================
    def build_mot(self):
        rng = self.rng
        centres, by_city = [], defaultdict(list)
        for city, locs in L.LOCALITIES.items():
            for loc in rng.sample(locs, min(len(locs), 2)):
                code = f"TC-{self.seq('centre'):03d}"
                centres.append({"centre_code": code, "centre_name": f"{loc[0]} PUC Centre",
                                "centre_kind": "PUC centre", "city": city,
                                "accreditation_no": f"PUC/{L.CITY_STATE[city][:2].upper()}/{rng.randint(1000, 9999)}"})
                by_city[(city, "PUC")].append(code)
        for city in ("New Delhi", "Gurugram", "Noida", "Mumbai", "Bengaluru", "Jaipur", "Chennai", "Kolkata",
                     "Ahmedabad", "Ludhiana", "Lucknow"):
            code = f"TC-{self.seq('centre'):03d}"
            centres.append({"centre_code": code, "centre_name": f"Automated Testing Station {city}",
                            "centre_kind": "Automated Testing Station", "city": city,
                            "accreditation_no": f"ATS/{rng.randint(100, 999)}"})
            by_city[(city, "ATS")].append(code)
        self.insert("mot", "test_centre", centres)

        inspections, defects, certs = [], [], []
        self.puc_valid = defaultdict(list)          # plate -> [(from, until)]
        inspectors = [f"{rng.choice(L.FIRST_MALE + L.FIRST_FEMALE)} {rng.choice(L.SURNAMES)}" for _ in range(30)]
        floor = self.ref - timedelta(days=365 * 4)
        for plate in sorted(self.fleet):
            v = self.vehicle(plate)
            city = self.vehicle_city[plate][0]
            first = v["first_reg"] or (self.ref - timedelta(days=rng.randint(400, 3000)))
            odo = rng.randint(2000, 9000)
            per_day = {"Motorcycle": (12, 30), "Goods carrier": (90, 220), "Bus": (120, 260)}.get(
                v["body_type"], (18, 45))
            last = first
            kinds = []
            if v["fuel"] != "Electric":
                kinds.append("PUC")
            if v["body_type"] in ("Goods carrier", "Bus"):
                kinds.append("Fitness")
            for kind in kinds:
                period = 365 if kind == "PUC" else (730 if (self.ref - first).days < 8 * 365 else 365)
                due = first + timedelta(days=period)
                while due < self.ref:
                    if rng.random() < 0.78:
                        day = due + timedelta(days=rng.randint(-20, 35))
                    else:
                        day = due + timedelta(days=rng.randint(60, 320))      # a lapse
                    if day >= self.ref:
                        break
                    if day > last:
                        odo += int((day - last).days * rng.uniform(*per_day))
                        last = day
                    if day < floor:
                        due = day + timedelta(days=period)
                        continue
                    outcome = "Pass" if rng.random() < (0.9 if kind == "PUC" else 0.82) else "Fail"
                    tries = [outcome] if outcome == "Pass" else ["Fail", "Pass"]
                    for attempt, result in enumerate(tries):
                        when = day + timedelta(days=attempt * rng.randint(2, 12))
                        if when >= self.ref:
                            break
                        ino = f"INS-{self.seq('insp'):07d}"
                        centre = rng.choice(by_city.get((city, "PUC" if kind == "PUC" else "ATS"))
                                            or by_city[("New Delhi", "PUC" if kind == "PUC" else "ATS")])
                        inspections.append({
                            "inspection_no": ino,
                            "subject_vehicle": plate if rng.random() < 0.7 else plate_text.format_as(plate, "hyphenated"),
                            "centre_code": centre, "inspected_on": when.isoformat(), "inspection_kind": kind,
                            "outcome": result, "odometer_km": odo, "inspector": rng.choice(inspectors)})
                        self.link(plate, "inspections", ino)
                        if result == "Fail":
                            pool = L.PUC_DEFECTS if kind == "PUC" else L.FITNESS_DEFECTS
                            for code, text, sev in rng.sample(pool, rng.randint(1, 2)):
                                value = {"PUC-CO": f"{rng.uniform(0.55, 1.4):.2f}", "PUC-HC": str(rng.randint(800, 1400)),
                                         "PUC-SMK": str(rng.randint(66, 85)), "PUC-LMB": f"{rng.uniform(1.04, 1.12):.2f}"}.get(code, "")
                                defects.append({"defect_id": self.seq("defect"), "inspection_no": ino,
                                                "defect_code": code, "defect_text": text.format(value=value),
                                                "severity": sev})
                        else:
                            until = when + timedelta(days=period - 1)
                            st = plate[:2]
                            cno = (f"PUCC/{st}/{when.year}/{self.seq('pucc'):06d}" if kind == "PUC"
                                   else f"FC/{st}/{when.year}/{self.seq('fc'):05d}")
                            certs.append({"certificate_no": cno, "inspection_no": ino, "certificate_kind": kind,
                                          "valid_from": when.isoformat(), "valid_until": until.isoformat()})
                            if kind == "PUC":
                                self.puc_valid[plate].append((when, until))
                    due = day + timedelta(days=period)
        self.insert("mot", "inspection", inspections)
        self.insert("mot", "inspection_defect", defects)
        self.insert("mot", "certificate", certs)

    def puc_ok(self, plate: str, day: date) -> bool:
        v = self.vehicle(plate)
        if v["fuel"] == "Electric":
            return True
        first = v["first_reg"]
        if first and day < first + timedelta(days=365):
            return True                                   # a new vehicle's first year is covered
        return any(lo <= day <= hi for lo, hi in self.puc_valid.get(plate, []))

    # ==================================================================
    # Insurance (holders, agents, receipts); claims come after the FIRs
    # ==================================================================
    def build_insurance(self):
        rng = self.rng
        agents = [{"agent_code": "DIRECT", "agent_name": "Direct (online)", "branch": "Online", "licence_no": None}]
        by_city = defaultdict(list)
        for city in L.LOCALITIES:
            for _ in range(2 if city in ("New Delhi", "Mumbai", "Bengaluru", "Gurugram") else 1):
                code = f"AG-{1000 + self.seq('agent')}"
                agents.append({"agent_code": code,
                               "agent_name": f"{rng.choice(L.FIRST_MALE + L.FIRST_FEMALE)} {rng.choice(L.SURNAMES)}",
                               "branch": city, "licence_no": f"IRDA/AGT/{rng.randint(100000, 999999)}"})
                by_city[city].append(code)
        self.insert("insurance", "agent", agents)
        surveyors, self.surveyor_by_city = [], defaultdict(list)
        for city in L.LOCALITIES:
            code = f"SRV-{self.seq('surveyor'):03d}"
            surveyors.append({"surveyor_code": code,
                              "surveyor_name": f"{rng.choice(L.FIRST_MALE)} {rng.choice(L.SURNAMES)}",
                              "licence_no": f"SLA/{rng.randint(10000, 99999)}", "city": city})
            self.surveyor_by_city[city].append(code)
        self.insert("insurance", "surveyor", surveyors)

        holders, holdings, receipts = {}, [], []
        self.holding = {}
        holder_of = {}
        for plate in sorted(self.policies):
            rows = sorted(self.policies[plate], key=lambda r: r["lo"])
            if plate not in self.fleet:
                continue
            v = self.vehicle(plate)
            pid = self.current_owner[plate]
            p = self.persons[pid]
            if pid not in holder_of:
                href = f"PH-{self.seq('holder'):06d}"
                holder_of[pid] = href
                dob = P.insurer_dob(rng, p.dob)
                holders[href] = {
                    "holder_ref": href, "holder_name": rows[0]["insured_name"],
                    "date_of_birth": dob.isoformat() if dob else None,
                    "contact_no": P.insurer_phone(rng, p.alt_mobile if p.alt_mobile and rng.random() < 0.6 else p.mobile),
                    "email_id": p.email if rng.random() < 0.75 else (None if rng.random() < 0.5 else P._email(rng, p.name, p.dob)),
                    "correspondence_address": P.insurer_address(rng, p.addr)}
                self.person_record(pid, "insurance.policyholder", href)
            href = holder_of[pid]
            city = self.vehicle_city[plate][0]
            agent = rng.choice(by_city.get(city) or ["DIRECT"]) if rng.random() < 0.7 else "DIRECT"
            nominee = f"{p.relative} ({'father' if p.relation != 'W/O' else 'husband'})" if rng.random() < 0.8 else None
            for r in rows:
                cc = L.ENGINE_CC.get(v["model"], 1200)
                age = max(0.0, ((r["lo"] - (v["first_reg"] or r["lo"])).days) / 365.0)
                price = L.PRICE_LAKH.get(v["model"], 6) * 100000
                dep = 0.05 if age < 0.5 else 0.15 if age < 1 else 0.2 if age < 2 else 0.3 if age < 3 \
                    else 0.4 if age < 4 else 0.5 if age < 5 else min(0.75, 0.5 + 0.05 * (age - 5))
                idv = int(round(price * (1 - dep), -3))
                tp = L.tp_premium(cc)
                if r["cover_kind"] == "Third party only":
                    sum_insured, premium = None, tp
                else:
                    sum_insured = idv
                    premium = tp + int(idv * (0.026 if r["cover_kind"] == "Comprehensive" else 0.006))
                premium = int(premium * 1.18)                      # with GST
                holdings.append({"policy_ref": r["policy_ref"], "holder_ref": href, "agent_code": agent,
                                 "sum_insured": sum_insured, "premium": premium, "nominee": nominee})
                self.holding[r["policy_ref"]] = holdings[-1]
                receipts.append({"receipt_no": f"RCPT-{self.seq('receipt'):07d}", "policy_ref": r["policy_ref"],
                                 "paid_on": (r["lo"] - timedelta(days=rng.choice([0, 0, 1, 3, 7]))).isoformat(),
                                 "amount": premium, "pay_mode": _weighted(rng, L.PAY_MODES)})
                self.link(plate, "policies", r["policy_ref"])
        self.insert("insurance", "policyholder", list(holders.values()))
        self.insert("insurance", "policy_holding", holdings)
        self.insert("insurance", "premium_receipt", receipts)

    # ==================================================================
    # Police: stations, persons, FIRs
    # ==================================================================
    def build_police(self):
        rng = self.rng
        self.stations = {}
        self.police_person = {}                       # pid -> person_id
        self.persons_rows, self.firs, self.fir_vehicles, self.parties = [], [], [], []
        self.fir_numbers = {r["case_ref"] for r in self.register.values() if r["case_ref"]}
        self.io_names = [f"{rng.choice(L.IO_RANKS)} {rng.choice(L.FIRST_MALE + L.FIRST_FEMALE)} {rng.choice(L.SURNAMES)}"
                         for _ in range(40)]
        self.thefts()
        self.accidents()
        self.insert("police", "police_station", sorted(self.stations.values(), key=lambda r: r["ps_code"]))
        self.insert("police", "person", self.persons_rows)
        self.insert("police", "fir", self.firs)
        self.insert("police", "fir_vehicle", self.fir_vehicles)
        self.insert("police", "fir_party", self.parties)
        self.insert("police", "traffic_offence", [
            {"offence_code": c, "offence_desc": d, "mv_act_section": s, "fine_inr": f}
            for c, d, s, f, _b, _cam in L.OFFENCES])

    def station(self, city: str, locality: str) -> str:
        key = (city, locality)
        if key not in self.stations:
            short = "".join(w[0] for w in city.split()).upper()
            code = f"PS-{short}-{len(self.stations) + 1:03d}"
            name = locality.replace(" II", "").replace(" I", "").replace(" Phase 1", "").replace(" Sector 7", "")
            self.stations[key] = {"ps_code": code, "ps_name": f"PS {name}", "district": city, "city": city}
        return self.stations[key]["ps_code"]

    def police_person_id(self, pid: str, when: date) -> str:
        if pid in self.police_person:
            return self.police_person[pid]
        p = self.persons[pid]
        prid = f"PRS-{self.seq('prs'):06d}"
        self.police_person[pid] = prid
        age = p.age_on(when) + (self.rng.choice([-1, 1]) if self.rng.random() < 0.1 else 0)
        self.persons_rows.append({
            "person_id": prid, "person_name": P.police_name(self.rng, p.name),
            "relative_name": f"{p.relation.title()} {p.relative}", "age": age,
            "phone": P.police_phone(self.rng, p.mobile) if self.rng.random() < 0.9 else None,
            "residence": P.police_address(self.rng, p.addr)})
        self.person_record(pid, "police.person", prid)
        return prid

    def new_fir_no(self, year: int) -> str:
        while True:
            no = f"FIR/{year}/{self.rng.randint(1000, 9999)}"
            if no not in self.fir_numbers:
                self.fir_numbers.add(no)
                return no

    def section(self, kind: str, when: date) -> str:
        ipc, bns = L.SECTIONS[kind]
        return bns if when.isoformat() >= L.BNS_FROM else ipc

    def thefts(self):
        rng = self.rng
        self.theft = {}
        for plate, reg in sorted(self.register.items()):
            if not reg["reported_stolen"] or not reg["case_ref"]:
                continue
            fir_no = reg["case_ref"]
            year = int(fir_no.split("/")[1])
            recovered = _d(reg["recovered_on"])
            lo, hi = date(year, 1, 1), min(date(year, 12, 31), self.ref - timedelta(days=5))
            if recovered:
                hi = min(hi, recovered - timedelta(days=3))
            if hi < lo:
                occurred = date(year, 1, 3)
                self.conflict("recovered_before_reported", plate=plate, fir=fir_no,
                              recovered_on=recovered.isoformat(), fir_year=year)
            else:
                covered = [(max(lo, p["lo"]), min(hi, p["hi"])) for p in self.policies.get(plate, [])
                           if p["lo"] <= hi and p["hi"] >= lo]
                if covered and rng.random() < 0.85:
                    occurred = _between(rng, *rng.choice(covered))
                else:
                    occurred = _between(rng, lo, hi)
            when = _at_time(rng, occurred, 0, 23)
            registered = when + timedelta(hours=rng.randint(3, 40))
            v = self.vehicle(plate) if plate in self.fleet else None
            pid = self.owner_on(plate, occurred) if v else None
            city = self.vehicle_city.get(plate, ("New Delhi", None))[0]
            home = self.persons[pid].addr["locality"] if pid else None
            locality = home if (home and rng.random() < 0.6) else rng.choice(L.LOCALITIES[city])[0]
            loc = L.locality_entry(city, locality)
            place = rng.choice([f"outside {loc[3][0]}, {locality}", f"parked near {rng.choice(loc[3])}, {locality}",
                                f"from the parking of {rng.choice(L.SOCIETIES)}, {locality}"])
            age = (self.ref - occurred).days
            status = ("Vehicle recovered" if recovered else
                      ("Untraced report filed" if age > 180 and rng.random() < 0.8 else "Under investigation"))
            self.firs.append({"fir_no": fir_no, "ps_code": self.station(city, locality),
                              "registered_at": _iso(registered), "occurred_at": _iso(when),
                              "occurrence_place": f"{place}, {'Delhi' if city == 'New Delhi' else city}",
                              "offence_head": "Motor vehicle theft", "act_section": self.section("theft", occurred),
                              "case_status": status, "io_name": rng.choice(self.io_names)})
            desc = describe(rng, v) if v else (reg["vehicle_desc"] or "vehicle")
            self.fir_vehicles.append({"fir_no": fir_no, "vehicle_no": police_plate(rng, plate),
                                      "vehicle_role": "Stolen vehicle", "vehicle_desc": desc})
            persons = []
            if pid:
                prid = self.police_person_id(pid, occurred)
                self.parties.append({"fir_no": fir_no, "person_id": prid, "party_role": "Complainant"})
                persons.append(pid)
            self.theft[plate] = {"fir": fir_no, "occurred": when, "recovered": recovered, "owner": pid}
            self.out["firs"][fir_no] = {"kind": "theft", "vehicles": [plate], "persons": persons,
                                        "occurred_at": _iso(when), "place": place, "city": city,
                                        "recovered_on": reg["recovered_on"]}
            self.link(plate, "firs", fir_no)

    def accidents(self, n=64, n_hit_and_run=6):
        rng = self.rng
        candidates = [m for m in self.rto_rows if m not in self.samples and m in self.fleet]
        start = max(date(2023, 1, 1), self.ref - timedelta(days=365 * 4))
        self.accident_list = []
        for i in range(n + n_hit_and_run):
            hit_and_run = i >= n
            if hit_and_run:
                pool = [r for r in self.reads if r["kind"] == "genuine" and r["true_plate"] in self.rto_rows
                        and r["true_plate"] not in self.samples and r["read_score"] and r["read_score"] > 0.8]
                anchor = rng.choice(pool)
                a = anchor["true_plate"]
                when = anchor["when"] - timedelta(minutes=rng.randint(6, 25))
                gname = anchor["gantry_location"]
                meta = L.GANTRY_META[gname]
                city, locality = meta[2], meta[5]
                place = f"about 2 km before {gname}"
            else:
                insured = [(m, p) for m in candidates for p in self.policies.get(m, [])
                           if p["hi"] > start and p["lo"] < self.ref - timedelta(days=10)]
                if rng.random() < 0.75:
                    a, pol = rng.choice(insured)
                    lo = max(start, pol["lo"], (self.vehicle(a)["first_reg"] or start) + timedelta(days=30))
                    day = _between(rng, lo, min(pol["hi"], self.ref - timedelta(days=10)))
                else:
                    a = rng.choice(candidates)
                    day = _between(rng, max(start, (self.vehicle(a)["first_reg"] or start) + timedelta(days=30)),
                                   self.ref - timedelta(days=10))
                when = _at_time(rng, day, 5, 23)
                city = self.vehicle_city[a][0]
                gantries = [g for g, m in L.GANTRY_META.items() if m[2] == city]
                if gantries and rng.random() < 0.45:
                    gname = rng.choice(gantries)
                    meta = L.GANTRY_META[gname]
                    locality = meta[5]
                    place = rng.choice([f"near {gname}", f"{gname} stretch"])
                else:
                    locality = rng.choice(L.LOCALITIES[city])[0]
                    loc = L.locality_entry(city, locality)
                    place = f"{rng.choice(loc[4])} near {rng.choice(loc[3])}, {locality}"
            day = when.date()
            same_city = [m for m in candidates if self.vehicle_city[m][0] == city and m != a]
            b = rng.choice(same_city) if (same_city and (hit_and_run or rng.random() < 0.6)) else None
            if b and (self.vehicle(b)["first_reg"] or day) > day:
                b = None
            if hit_and_run and not b:
                continue
            severity = _weighted(rng, [("hurt", 0.65), ("grievous", 0.25), ("death", 0.10)])
            kind = {"hurt": "rash_driving_hurt", "grievous": "rash_driving_grievous",
                    "death": "rash_driving_death"}[severity]
            head = {"hurt": "Rash driving causing hurt", "grievous": "Rash driving causing grievous hurt",
                    "death": "Rash driving causing death"}[severity]
            if hit_and_run:
                head = "Hit and run - " + head[0].lower() + head[1:]
            fir_no = self.new_fir_no(day.year)
            age = (self.ref - day).days
            status = ("Under investigation" if age < 120 else
                      _weighted(rng, [("Charge-sheet filed", 0.5), ("Compromised", 0.15), ("Closed", 0.1),
                                      ("Under investigation", 0.25)]))
            if hit_and_run and status == "Charge-sheet filed":
                status = "Under investigation"
            self.firs.append({"fir_no": fir_no, "ps_code": self.station(city, locality),
                              "registered_at": _iso(when + timedelta(hours=rng.randint(1, 20))),
                              "occurred_at": _iso(when),
                              "occurrence_place": f"{place}, {'Delhi' if city == 'New Delhi' else city}",
                              "offence_head": head, "act_section": self.section(kind, day),
                              "case_status": status, "io_name": rng.choice(self.io_names)})
            va = self.vehicle(a)
            persons, vehicles = [], [a]
            if hit_and_run:
                mark = plate_text.parse(a)
                partial = f"{mark[0]} {mark[1]} {mark[2][:1]}{'*' * (len(mark[2]) - 1)} {mark[3][:2]}**"
                self.fir_vehicles.append({"fir_no": fir_no, "vehicle_no": "UNKNOWN",
                                          "vehicle_role": "Offending vehicle (fled)",
                                          "vehicle_desc": f"{describe(rng, va, casual=True)}, number partly seen as {partial}"})
                self.out["hit_and_run"].append({"fir": fir_no, "true_plate": a, "partial": partial,
                                                "read_id": anchor["read_id"], "gantry": gname})
            else:
                self.fir_vehicles.append({"fir_no": fir_no, "vehicle_no": police_plate(rng, a),
                                          "vehicle_role": "Offending vehicle", "vehicle_desc": describe(rng, va)})
                driver = self.owner_on(a, day)
                if rng.random() < 0.15 or not driver:
                    driver = self.new_person(city, born_before=day - timedelta(days=365 * 19)).pid
                self.parties.append({"fir_no": fir_no, "person_id": self.police_person_id(driver, day),
                                     "party_role": "Accused"})
                persons.append(driver)
            if b:
                vb = self.vehicle(b)
                self.fir_vehicles.append({"fir_no": fir_no, "vehicle_no": police_plate(rng, b),
                                          "vehicle_role": "Victim vehicle", "vehicle_desc": describe(rng, vb)})
                vehicles.append(b)
                comp = self.owner_on(b, day)
                if comp:
                    self.parties.append({"fir_no": fir_no, "person_id": self.police_person_id(comp, day),
                                         "party_role": "Complainant"})
                    persons.append(comp)
                    if rng.random() < 0.5:
                        self.parties.append({"fir_no": fir_no, "person_id": self.police_person_id(comp, day),
                                             "party_role": "Injured"})
            for _ in range(rng.randint(0, 2)):
                q = self.new_person(city, born_before=day - timedelta(days=365 * 16)).pid
                self.parties.append({"fir_no": fir_no, "person_id": self.police_person_id(q, day),
                                     "party_role": rng.choice(["Injured", "Witness", "Witness"])})
                persons.append(q)
            info = {"kind": "hit_and_run" if hit_and_run else "accident", "vehicles": vehicles,
                    "persons": persons, "occurred_at": _iso(when), "place": place, "city": city,
                    "severity": severity}
            self.out["firs"][fir_no] = info
            self.accident_list.append((fir_no, when, vehicles, city, place, hit_and_run))
            for m in vehicles:
                self.link(m, "firs", fir_no)

    # ==================================================================
    # Claims
    # ==================================================================
    def insurer_fir_ref(self, fir_no: str, ps_name: str) -> str:
        _, year, num = fir_no.split("/")
        return self.rng.choice([
            f"FIR No. {num}/{year}, {ps_name}", f"{num}/{year}", f"FIR {num}/{year[2:]}",
            f"fir no {num} dt {year}", f"FIR-{num}-{year} {ps_name}", fir_no])

    def build_claims(self):
        rng = self.rng
        claims = []
        ps_name = {f["fir_no"]: next(s["ps_name"] for s in self.stations.values() if s["ps_code"] == f["ps_code"])
                   for f in self.firs}

        def new_claim(plate, policy, loss_day, loss_type, location, fir=None, estimate=None):
            city = self.vehicle_city.get(plate, ("New Delhi", None))[0]
            no = f"CLM-{self.seq('claim'):07d}"
            row = {"claim_no": no, "policy_ref": policy["policy_ref"],
                   "surveyor_code": rng.choice(self.surveyor_by_city.get(city) or ["SRV-001"]),
                   "loss_date": loss_day.isoformat(), "intimated_on": None, "loss_type": loss_type,
                   "loss_location": location, "police_report_no": self.insurer_fir_ref(fir, ps_name[fir]) if fir else None,
                   "estimate_amount": estimate, "settled_amount": None, "claim_status": None, "closed_on": None}
            claims.append(row)
            self.out["claims"][no] = {"plate": plate, "policy": policy["policy_ref"], "fir": fir,
                                      "loss_type": loss_type}
            self.link(plate, "claims", no)
            return row

        # ---- theft claims ----
        for plate, t in sorted(self.theft.items()):
            day = t["occurred"].date()
            pol = self.insured_on(plate, day)
            if not pol:
                continue
            idv = self.holding.get(pol["policy_ref"], {}).get("sum_insured")
            if pol["cover_kind"] == "Third party only":
                if rng.random() < 0.35:
                    c = new_claim(plate, pol, day, "Theft", self.out["firs"][t["fir"]]["place"], t["fir"], None)
                    c["intimated_on"] = (day + timedelta(days=rng.randint(1, 4))).isoformat()
                    c["claim_status"] = "Repudiated - no theft cover"
                    c["closed_on"] = (day + timedelta(days=rng.randint(10, 30))).isoformat()
                continue
            c = new_claim(plate, pol, day, "Theft", self.out["firs"][t["fir"]]["place"], t["fir"], idv)
            delay = rng.choice([1, 1, 2, 3, 4, 6, 15])
            c["intimated_on"] = (day + timedelta(days=delay)).isoformat()
            age = (self.ref - day).days
            if t["recovered"] and (t["recovered"] - day).days < 200:
                c["claim_status"] = "Withdrawn - vehicle recovered"
                c["closed_on"] = (t["recovered"] + timedelta(days=rng.randint(3, 20))).isoformat()
            elif delay > 7:
                c["claim_status"] = "Repudiated - late intimation"
                c["closed_on"] = (day + timedelta(days=rng.randint(40, 90))).isoformat()
            elif age > 150:
                c["claim_status"] = "Settled"
                c["settled_amount"] = int(round((idv or 0) * rng.uniform(0.9, 1.0), -2))
                closed = day + timedelta(days=rng.randint(90, 200))
                c["closed_on"] = min(closed, self.ref - timedelta(days=1)).isoformat()
                seen = [r for r in self.reads_of.get(plate, []) if r["when"].date() > _d(c["closed_on"])]
                if seen:
                    self.conflict("theft_claim_settled_vehicle_seen", plate=plate, claim=c["claim_no"],
                                  fir=t["fir"], settled_on=c["closed_on"], reads=[r["read_id"] for r in seen])
            else:
                c["claim_status"] = "Under investigation"

        # ---- accident claims ----
        for fir_no, when, vehicles, city, place, hit_and_run in self.accident_list:
            day = when.date()
            for k, plate in enumerate(vehicles):
                if hit_and_run and k == 0:
                    continue                                   # the fleeing driver does not claim
                pol = self.insured_on(plate, day)
                if not pol:
                    if k == 0:
                        self.conflict("uninsured_in_accident", plate=plate, fir=fir_no, date=day.isoformat())
                        self.pending_noins.append((plate, when, place, city))
                    continue
                if pol["cover_kind"] != "Comprehensive" or rng.random() > 0.75:
                    continue
                est = int(round(rng.uniform(12000, 260000), -2))
                c = new_claim(plate, pol, day, "Own damage - collision", place,
                              fir_no if rng.random() < 0.85 else None, est)
                c["intimated_on"] = (day + timedelta(days=rng.randint(0, 3))).isoformat()
                age = (self.ref - day).days
                if age < 25:
                    c["claim_status"] = "Under survey"
                elif age < 60:
                    c["claim_status"] = "Approved - repair in progress"
                elif rng.random() < 0.06:
                    c["claim_status"] = "Repudiated - driver's licence invalid"
                    c["closed_on"] = (day + timedelta(days=rng.randint(20, 50))).isoformat()
                else:
                    c["claim_status"] = "Settled"
                    c["settled_amount"] = int(round(est * rng.uniform(0.68, 0.96), -2))
                    c["closed_on"] = (day + timedelta(days=rng.randint(15, 70))).isoformat()

        # ---- own-damage claims with no police report ----
        comp = [(plate, p) for plate, ps in self.policies.items() for p in ps
                if p["cover_kind"] == "Comprehensive" and plate in self.fleet]
        for plate, pol in rng.sample(comp, min(90, len(comp))):
            lo, hi = pol["lo"], min(pol["hi"], self.ref - timedelta(days=5))
            if hi <= lo:
                continue
            city = self.vehicle_city[plate][0]
            loss = _weighted(rng, L.LOSS_TYPES_OD)
            day = _between(rng, lo, hi)
            if loss == "Own damage - flood":
                if city not in ("Mumbai", "Bengaluru", "Chennai", "Gurugram", "Kolkata"):
                    loss = "Glass breakage"
                else:
                    monsoon = [d for d in (date(y, m, 15) for y in range(lo.year, hi.year + 1) for m in (7, 8, 9))
                               if lo <= d <= hi]
                    if not monsoon:
                        loss = "Glass breakage"
                    else:
                        day = rng.choice(monsoon) + timedelta(days=rng.randint(-10, 10))
            locality = rng.choice(L.LOCALITIES[city])[0]
            est = {"Glass breakage": rng.uniform(6000, 32000), "Own damage - flood": rng.uniform(40000, 320000),
                   "Fire": rng.uniform(90000, 400000), "Vandalism": rng.uniform(5000, 45000)}.get(loss, rng.uniform(8000, 90000))
            c = new_claim(plate, pol, day, loss, f"{locality}, {city}", None, int(round(est, -2)))
            c["intimated_on"] = (day + timedelta(days=rng.randint(0, 6))).isoformat()
            if (self.ref - day).days < 30:
                c["claim_status"] = "Under survey"
            elif rng.random() < 0.08:
                c["claim_status"] = "Repudiated - damage not covered"
                c["closed_on"] = (day + timedelta(days=rng.randint(15, 45))).isoformat()
            else:
                c["claim_status"] = "Settled"
                c["settled_amount"] = int(round(c["estimate_amount"] * rng.uniform(0.7, 0.97), -2))
                c["closed_on"] = (day + timedelta(days=rng.randint(10, 60))).isoformat()
        for c in claims:
            if c["closed_on"] and c["closed_on"] >= self.ref.isoformat():
                c["closed_on"], c["settled_amount"] = None, None
                c["claim_status"] = "Approved - repair in progress" if c["loss_type"] != "Theft" else "Under investigation"
        self.insert("insurance", "claim", claims)

    # ==================================================================
    # Camera
    # ==================================================================
    def build_camera(self):
        rng = self.rng
        gantries, units, unit_of = [], [], defaultdict(list)
        for name, (lat, lon) in data_generator.GANTRIES.items():
            code, road, city, limit, lanes, _loc = L.GANTRY_META[name]
            gantries.append({"gantry_code": code, "gantry_name": name, "road": road, "city": city,
                             "latitude": lat, "longitude": lon, "speed_limit_kmh": limit})
            for facing in (("Northbound", "Southbound") if rng.random() < 0.5 else ("Eastbound", "Westbound")):
                cc = f"{code}-{facing[0]}"
                units.append({"camera_code": cc, "gantry_code": code, "facing": facing, "lane_count": lanes // 2,
                              "commissioned_on": date(rng.randint(2019, 2024), rng.randint(1, 12), rng.randint(1, 28)).isoformat(),
                              "unit_model": rng.choice(L.CAMERA_MODELS)})
                unit_of[name].append((cc, facing, lanes // 2))
        self.insert("camera", "gantry", gantries)
        self.insert("camera", "camera_unit", units)
        captures, alerts = [], []
        self.overspeed = []
        for r in self.reads:
            name = r["gantry_location"]
            code, road, city, limit, lanes, _loc = L.GANTRY_META[name]
            cc, facing, nl = rng.choice(unit_of[name])
            body = (self.fleet.get(r["true_plate"]) or {}).get("body_type") or r["seen_type"]
            cap = limit * (0.8 if body in ("Bus", "Goods carrier") else 1.0)
            if rng.random() < 0.075:
                speed = int(limit * rng.uniform(1.12, 1.5))
            else:
                speed = int(min(limit * 1.08, max(18, rng.gauss(cap * 0.82, cap * 0.12))))
            captures.append({"read_id": r["read_id"], "camera_code": cc, "lane": rng.randint(1, nl),
                             "measured_speed_kmh": speed, "direction": facing})
            r["speed"], r["limit"] = speed, limit
            mark = plate_text.normalise(r["observed_mark"] or "")
            raised = r["when"] + timedelta(seconds=rng.randint(2, 40))
            if speed > limit * 1.1:
                aid = f"ALT-{self.seq('alert'):06d}"
                valid = bool(mark) and plate_text.is_valid(mark)
                alerts.append({"alert_id": aid, "read_id": r["read_id"], "alert_kind": "Over-speed",
                               "alert_detail": f"{speed} km/h in a {limit} km/h zone",
                               "raised_at": _iso(raised), "forwarded_ref": None})
                if valid:
                    self.overspeed.append((r, alerts[-1], mark))
                else:
                    alerts[-1]["alert_detail"] += "; not forwarded: plate unreadable"
            t = self.theft.get(r["true_plate"]) if r["true_plate"] else None
            if (t and r["kind"] == "genuine" and r["when"] > t["occurred"]
                    and not (t["recovered"] and r["when"].date() >= t["recovered"])):
                if mark == r["true_plate"]:
                    alerts.append({"alert_id": f"ALT-{self.seq('alert'):06d}", "read_id": r["read_id"],
                                   "alert_kind": "Hotlist: reported stolen",
                                   "alert_detail": f"{mark} is on the stolen-vehicle hotlist",
                                   "raised_at": _iso(raised), "forwarded_ref": t["fir"]})
                self.conflict("seen_after_theft", plate=r["true_plate"], fir=t["fir"], read_id=r["read_id"],
                              observed_on=_iso(r["when"]), alerted=mark == r["true_plate"])
        self.insert("camera", "read_capture", captures)
        self.alerts = alerts

    # ==================================================================
    # Challans
    # ==================================================================
    def challan_no(self, state: str, when: datetime) -> str:
        return f"{state}{when:%y%m%d}{self.seq('challan'):06d}"

    def challan_status(self, when: datetime, stolen=False):
        rng = self.rng
        age = (self.ref - when.date()).days
        if age < 15:
            return "Pending", None
        if stolen and rng.random() < 0.5:
            return "Cancelled", None
        r = rng.random()
        if r < 0.48:
            return "Paid", (when.date() + timedelta(days=rng.randint(0, min(45, age)))).isoformat()
        if r < 0.80 or age < 90:
            return "Pending", None
        if r < 0.94:
            return "Sent to virtual court", None
        return "Disposed by court", (when.date() + timedelta(days=rng.randint(60, min(200, age)))).isoformat()

    def build_challans(self):
        rng = self.rng
        offences = {c: (d, s, f, b, cam) for c, d, s, f, b, cam in L.OFFENCES}
        rows = []

        def add(plate_written, true_plate, code, when, place, read_id, by, source, state):
            stolen = bool(self.theft.get(true_plate) and when > self.theft[true_plate]["occurred"]
                          and not self.theft[true_plate]["recovered"])
            status, paid = self.challan_status(when, stolen)
            no = self.challan_no(state, when)
            rows.append({"challan_no": no, "vehicle_no": plate_written, "offence_code": code,
                         "issued_at": _iso(when), "place": place, "evidence_read_id": read_id,
                         "issued_by": by, "fine_inr": offences[code][2], "challan_status": status, "paid_on": paid})
            self.out["challans"][no] = {"true_plate": true_plate, "written": plate_written, "source": source,
                                        "read_id": read_id, "after_theft": stolen}
            if true_plate:
                self.link(true_plate, "challans", no)
            if stolen:
                self.conflict("challan_after_theft", plate=true_plate, challan=no,
                              fir=self.theft[true_plate]["fir"])
            return rows[-1]

        # ---- from the cameras: one per forwarded over-speed alert ----
        for r, alert, mark in self.overspeed:
            meta = L.GANTRY_META[r["gantry_location"]]
            body = r["seen_type"] if r["seen_type"] not in (None, "UNKNOWN") else \
                (self.fleet.get(r["true_plate"]) or {}).get("body_type", "Hatchback")
            code = "OVS-MHV" if body in ("Bus", "Goods carrier") else "OVS-LMV"
            when = r["when"] + timedelta(hours=rng.randint(2, 40))
            state = {"New Delhi": "DL", "Gurugram": "HR", "Noida": "UP", "Ghaziabad": "UP", "Mumbai": "MH",
                     "Bengaluru": "KA", "Jaipur": "RJ"}.get(meta[2], "DL")
            ch = add(mark, r["true_plate"], code, when, r["gantry_location"], r["read_id"],
                     f"ANPR {meta[0]}", "camera", state)
            alert["forwarded_ref"] = ch["challan_no"]
            if r["true_plate"] and mark != r["true_plate"]:
                self.conflict("challan_to_misread_plate", challan=ch["challan_no"], written=mark,
                              true_plate=r["true_plate"], read_id=r["read_id"],
                              registered=mark in self.rto_rows)
        # ---- uninsured vehicles in an accident ----
        for plate, when, place, city in self.pending_noins:
            add(police_plate(rng, plate), plate, "NOINS", when + timedelta(hours=rng.randint(1, 6)), place, None,
                rng.choice(self.io_names), "accident", self.state_of(city))

        # ---- by officers on the street ----
        regular = [m for m in self.rto_rows if m not in self.samples and m in self.fleet]
        repeaters = rng.sample(regular, 40)
        targets = [(m, rng.randint(3, 8)) for m in repeaters]
        targets += [(m, 1) for m in rng.sample(regular, 220)]
        for plate, t in self.theft.items():
            if not t["recovered"] and plate in self.rto_rows and rng.random() < 0.35:
                targets.append((plate, -rng.randint(1, 2)))           # negative: after the theft
        start = self.ref - timedelta(days=365 * 3)
        for plate, k in targets:
            v = self.vehicle(plate)
            city, _loc = self.vehicle_city[plate]
            after = None
            if k < 0:
                after, k = self.theft[plate]["occurred"].date() + timedelta(days=5), -k
            for _ in range(k):
                lo = max(start, after or start, (v["first_reg"] or start) + timedelta(days=10))
                day = _between(rng, lo, self.ref - timedelta(days=1))
                when = _at_time(rng, day, 7, 23)
                for _try in range(10):
                    pool = [(c, STREET_WEIGHT.get(c, 1.0)) for c, (d, s, f, b, cam) in offences.items()
                            if (b is None or v["body_type"] in b) and c not in ("OVS-LMV", "OVS-MHV")]
                    code = _weighted(rng, pool)
                    if code == "NOINS" and self.insured_on(plate, day):
                        continue
                    if code == "NOPUC" and self.puc_ok(plate, day):
                        continue
                    break
                else:
                    code = "PRK"
                other_city = rng.random() < 0.12
                c2 = rng.choice(list(L.LOCALITIES)) if other_city else city
                loc = rng.choice(L.LOCALITIES[c2])
                place = rng.choice([f"{rng.choice(loc[4])}, {loc[0]}", f"near {rng.choice(loc[3])}, {loc[0]}"])
                by = rng.choice(self.io_names) if rng.random() < 0.6 else f"HHD-{self.state_of(c2)}-{rng.randint(1000, 9999)}"
                add(police_plate(rng, plate), plate, code, when, f"{place}, {'Delhi' if c2 == 'New Delhi' else c2}",
                    None, by, "officer", self.state_of(c2))
        rows.sort(key=lambda r: r["issued_at"])
        self.challans = rows
        self.insert("police", "challan", rows)
        self.insert("camera", "read_alert", self.alerts)

    def state_of(self, city: str) -> str:
        for st, cities in L.STATE_CITIES.items():
            if any(c == city for c, _w in cities):
                return st
        return "DL"

    # ==================================================================
    def run(self):
        self.log(f"Phase 3 expansion (reference date {self.ref}, seed {SEED})")
        for name, con in self.con.items():
            schema.create(con, name)
        self.load_legacy()
        self.make_owners()
        self.pending_noins = []
        self.build_rto()
        self.build_mot()
        self.build_insurance()
        self.build_police()
        self.build_claims()
        self.build_camera()
        self.build_challans()
        self.finish_rto()
        for name, con in self.con.items():
            con.commit()
            schema.create_indexes(con, name)
            con.close()
        out = dict(self.out)
        out["vehicles"] = {k: dict(v) for k, v in self.out["vehicles"].items()}
        out["persons_truth"] = {pid: {"name": p.name, "dob": p.dob.isoformat(), "mobile": p.mobile,
                                      "alt_mobile": p.alt_mobile, "email": p.email, "addr": p.addr,
                                      "relative": p.relative, "gender": p.gender}
                                for pid, p in self.persons.items()}
        out["current_owner"] = self.current_owner
        out["counts"] = self.counts
        with open(os.path.join(self.here, GT_FILE), "w") as fh:
            json.dump(out, fh, indent=1, default=str)
        self.report()
        return out

    def report(self):
        if not self.verbose:
            return
        by_db = defaultdict(list)
        for key, n in self.counts.items():
            db, table = key.split(".")
            by_db[db].append((table, n))
        for db in DBS:
            tables = ", ".join(f"{t} {n}" for t, n in by_db[db])
            print(f"  {db:<10} {tables}")
        kinds = defaultdict(int)
        for c in self.out["conflicts"]:
            kinds[c["kind"]] += 1
        print("  cross-agency disagreements injected or arising: " +
              ", ".join(f"{k} {v}" for k, v in sorted(kinds.items())))


def main(argv=None):
    Expansion().run()


if __name__ == "__main__":
    main()
