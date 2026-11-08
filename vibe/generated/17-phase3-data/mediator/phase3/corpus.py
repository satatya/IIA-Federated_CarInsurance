"""
The unstructured documents each agency holds, and a small slice of the web.

Every document is written from the structured rows the expansion produced, in
the voice of whoever wrote it: the complainant's statement in an FIR, a
call-centre note at the insurer, a surveyor's report, an e-challan notice, a
transfer note at the RTO, a PUC failure slip, a news report, a social post.
So a document agrees with the databases where its writer would have known the
facts, and disagrees where its writer would not (a reporter gives only part
of a plate; a car owner insists a challan is not theirs).

Some documents are scans: the page is rendered to an image with print noise,
saved as an image-only PDF, and read back with the same OCR engine Part B
uses for plates. The text a search sees for a scan is the OCR output, misreads
included -- nobody typed it in.

Output, per node, in phase3_docs/<node>/:
    files/<doc_id>.txt|.pdf|.jpg   the documents
    catalog.jsonl                  doc id, kind, title, date, file, text the index sees
    index.db                       built by node_template/doc_index.py
The truth (which vehicle, FIR, claim, challan or person each document is
about) goes to gt_phase3.json["docs"], which is never shipped.
"""
from __future__ import annotations

import json
import os
import random
import shutil
import sqlite3
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "node_template"))

from matching import plate_text                       # noqa: E402
import doc_index                                      # noqa: E402

from . import lexicon as L                             # noqa: E402
from . import people as P                              # noqa: E402

SEED = 20251014 + 5
OUT = "phase3_docs"
NODES = ("police", "insurance", "rto", "camera", "mot", "web")
PREFIX = {"police": "PD", "insurance": "ID", "rto": "RD", "camera": "CD", "mot": "MD", "web": "WD"}
FONT = os.path.join(HERE, "assets", "fonts", "DejaVuSans.ttf")
FONT_MONO = os.path.join(HERE, "assets", "fonts", "DejaVuSansMono.ttf")


# ======================================================================
# Writing helpers
# ======================================================================
def _dt(value) -> Optional[datetime]:
    if not value:
        return None
    text = str(value)
    return datetime.fromisoformat(text[:19]) if len(text) > 10 else datetime.fromisoformat(text[:10] + "T00:00:00")


def say_date(rng, d) -> str:
    d = d if isinstance(d, (date, datetime)) else _dt(d)
    return rng.choice([d.strftime("%d/%m/%Y"), d.strftime("%d.%m.%Y"), f"{d.day} {d:%B %Y}",
                       f"{d:%B} {d.day}, {d.year}", d.strftime("%d-%m-%y")])


def say_time(rng, t: datetime) -> str:
    h = t.hour % 12 or 12
    return rng.choice([f"{h}:{t.minute:02d} {'PM' if t.hour >= 12 else 'AM'}", f"{t:%H:%M} hrs",
                       f"about {h} {'pm' if t.hour >= 12 else 'am'}"])


def write_plate(rng, mark: str, casual=False) -> str:
    """A plate as a person writes it: grouped, hyphenated, lower case, sometimes run together."""
    if not plate_text.parse(mark):
        return mark
    styles = ["hyphenated", "spaced", "compact"]
    style = rng.choice(styles)
    text = mark if style == "compact" else plate_text.format_as(mark, style)
    if casual and rng.random() < 0.3:
        text = text.lower()
    return text


def partial_plate(rng, mark: str) -> str:
    parts = plate_text.parse(mark)
    if not parts:
        return mark
    st, dist, series, num = parts
    return rng.choice([f"{st} {dist} {series} **{num[-2:]}", f"{st}-{dist}-{series[:1]}{'*' * (len(series) - 1)}-{num[:2]}**",
                       f"{st} {dist}{series} ending {num[-2:]}"])


def from_place(place: str) -> str:
    """'parked near X' -> 'from near X', for 'stolen ...'."""
    for head, rep in (("parked near ", "from near "), ("outside ", "from outside ")):
        if place.startswith(head):
            return rep + place[len(head):]
    return place


def at_place(place: str) -> str:
    """'from the parking of X' -> 'in the parking of X', for 'was parked ...'."""
    for head, rep in (("parked near ", "near "), ("from the parking of ", "in the parking of ")):
        if place.startswith(head):
            return rep + place[len(head):]
    return place


def rupees(n) -> str:
    n = int(n or 0)
    s = str(n)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return f"Rs {s}"


# ======================================================================
# Scans: render a page, add print noise, save an image-only PDF, OCR it
# ======================================================================
def render_page(lines: List[str], seed: int, title: str = None):
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    rng = random.Random(seed)
    W, H = 1000, 1414
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)
    body = ImageFont.truetype(rng.choice([FONT, FONT_MONO]), rng.choice([19, 20, 21]))
    head = ImageFont.truetype(FONT, 30)
    y = 70
    if title:
        d.text((70, y), title, font=head, fill=20)
        y += 60
        d.line((70, y - 12, W - 70, y - 12), fill=60, width=2)
    for line in lines:
        while len(line) > 74:
            cut = line.rfind(" ", 0, 74)
            cut = cut if cut > 30 else 74
            d.text((70, y), line[:cut], font=body, fill=rng.randint(10, 60))
            y += 34
            line = "    " + line[cut:].strip()
        d.text((70, y), line, font=body, fill=rng.randint(10, 60))
        y += 34
        if y > H - 120:
            break
    # a rubber stamp and a signature scrawl
    sx, sy = rng.randint(560, 760), min(H - 260, y + rng.randint(30, 90))
    d.ellipse((sx, sy, sx + 190, sy + 120), outline=110, width=4)
    d.text((sx + 28, sy + 46), rng.choice(["RECEIVED", "VERIFIED", "OFFICE COPY"]), font=body, fill=110)
    pts = [(120 + i * 9, sy + 60 + int(14 * rng.uniform(-1, 1))) for i in range(30)]
    d.line(pts, fill=40, width=2)
    img = img.rotate(rng.uniform(-1.6, 1.6), fillcolor=255, resample=Image.BICUBIC)
    img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.5, 1.1)))
    px = img.load()
    for _ in range(rng.randint(2500, 6000)):                 # toner specks
        x, yy = rng.randrange(W), rng.randrange(H)
        px[x, yy] = rng.randint(0, 120)
    if rng.random() < 0.5:                                    # a fold line
        fy = rng.randint(H // 3, 2 * H // 3)
        d2 = ImageDraw.Draw(img)
        d2.line((0, fy, W, fy + rng.randint(-6, 6)), fill=185, width=3)
    return img


_OCR = None


def _ocr_init():
    global _OCR
    from rapidocr_onnxruntime import RapidOCR
    _OCR = RapidOCR()
    _OCR.use_angle_cls = False


def _ocr_job(job):
    """Render one scan, save it as PDF (or JPEG), OCR it. Runs in a worker process."""
    import numpy as np
    if job["kind"] == "page":
        img = render_page(job["lines"], job["seed"], job.get("title"))
        img.save(job["path"], "PDF", resolution=110.0)
    else:
        # A photo of a plate: read it the way Part B reads an uploaded photo.
        from matching import ocr, plate_render
        img, _box = plate_render.render_plate(job["plate"], quality=job["quality"], seed=job["seed"])
        img = plate_render.degrade_photo(img, seed=job["seed"])
        img.convert("RGB").save(job["path"], "JPEG", quality=80)
        hyps = ocr.read_image(img).get("hypotheses", [])
        if not hyps:
            return job["doc_id"], "(no reading)", 0.0
        top = hyps[0]["mark"]
        alts = [h["mark"] for h in hyps[1:3]]
        text = f"{top}" + (f" (other readings: {', '.join(alts)})" if alts else "")
        total = sum(h["weight"] for h in hyps) or 1.0
        return job["doc_id"], text, round(hyps[0]["weight"] / total, 3)
    res, _ = _OCR(np.array(img.convert("RGB")))
    res = res or []
    res.sort(key=lambda r: (round(min(p[1] for p in r[0]) / 18), min(p[0] for p in r[0])))
    text = "\n".join(r[1] for r in res)
    conf = sum(float(r[2]) for r in res) / len(res) if res else 0.0
    return job["doc_id"], text, round(conf, 3)


# ======================================================================
class Corpus:
    def __init__(self, here=HERE, seed=SEED, out=OUT, verbose=True, workers=2):
        self.here = here
        self.rng = random.Random(seed)
        self.out_dir = os.path.join(here, out)
        self.verbose = verbose
        self.workers = workers
        with open(os.path.join(here, "gt_phase3.json")) as fh:
            self.gt3 = json.load(fh)
        with open(os.path.join(here, "ground_truth.json")) as fh:
            self.gt = json.load(fh)
        self.ref = date.fromisoformat(self.gt3["reference_date"])
        self.db = {}
        for name in ("rto", "insurance", "police", "camera", "mot"):
            con = sqlite3.connect(f"file:{os.path.join(here, name + '.db')}?mode=ro", uri=True)
            con.row_factory = sqlite3.Row
            self.db[name] = con
        self.docs: Dict[str, List[Dict]] = defaultdict(list)
        self.truth: Dict[str, Dict] = {}
        self.scans: List[Dict] = []
        self.persons = self.gt3["persons_truth"]
        self.fleet = self.gt["vehicles"]
        self._n = defaultdict(int)

    def q(self, db, sql, *args):
        return [dict(r) for r in self.db[db].execute(sql, args).fetchall()]

    def add(self, node, kind, title, created, text=None, about=None, scan=None, photo=None,
            distractor=False, file_from=None):
        self._n[node] += 1
        doc_id = f"{PREFIX[node]}-{self._n[node]:05d}"
        created = created if isinstance(created, str) else created.strftime("%Y-%m-%d %H:%M:%S") \
            if isinstance(created, datetime) else created.isoformat()
        rec = {"doc_id": doc_id, "kind": kind, "title": title, "created_at": created,
               "file": None, "mime": "text/plain", "text": text, "ocr_conf": None}
        if scan is not None:
            rec["file"], rec["mime"] = f"files/{doc_id}.pdf", "application/pdf"
            self.scans.append({"kind": "page", "doc_id": doc_id, "node": node, "lines": scan,
                               "title": title.split(" - ")[0].upper(), "seed": self.rng.randint(1, 10 ** 9)})
        elif photo is not None:
            rec["file"], rec["mime"] = f"files/{doc_id}.jpg", "image/jpeg"
            self.scans.append({"kind": "photo", "doc_id": doc_id, "node": node, "plate": photo,
                               "quality": self.rng.choice(["fair", "poor", "good"]),
                               "seed": self.rng.randint(1, 10 ** 9)})
        elif file_from is not None:
            rec["file"], rec["mime"] = f"files/{doc_id}.jpg", "image/jpeg"
            rec["_copy"] = file_from
        else:
            rec["file"] = f"files/{doc_id}.txt"
        self.docs[node].append(rec)
        ab = {k: sorted(set(v)) for k, v in (about or {}).items() if v}
        self.truth[doc_id] = {"node": node, "kind": kind, "about": ab, "distractor": distractor}
        return rec

    def owner_name_of(self, mark: str) -> Optional[str]:
        """The name an e-challan notice prints: the current owner on the RTO register."""
        rows = self.q("rto", "SELECT holder_name FROM vehicle_register WHERE "
                             "UPPER(REPLACE(REPLACE(registration_mark,' ',''),'-','')) = ?", mark)
        return rows[0]["holder_name"] if rows else None

    def pid_of_police_person(self, person_id):
        for pid, rec in self.gt3["persons"].items():
            if person_id in rec["records"].get("police.person", []):
                return pid
        return None

    # ==================================================================
    # Police
    # ==================================================================
    def police(self):
        rng = self.rng
        ps = {r["ps_code"]: r for r in self.q("police", "SELECT * FROM police_station")}
        persons = {r["person_id"]: r for r in self.q("police", "SELECT * FROM person")}
        parties = defaultdict(list)
        for r in self.q("police", "SELECT * FROM fir_party"):
            parties[r["fir_no"]].append(r)
        vehicles = defaultdict(list)
        for r in self.q("police", "SELECT * FROM fir_vehicle"):
            vehicles[r["fir_no"]].append(r)
        firs = self.q("police", "SELECT * FROM fir ORDER BY registered_at")
        scan_firs = set(f["fir_no"] for f in rng.sample(firs, 30))
        self.fir_rows = {f["fir_no"]: f for f in firs}
        for f in firs:
            info = self.gt3["firs"].get(f["fir_no"], {})
            plates = info.get("vehicles", [])
            pids = info.get("persons", [])
            occurred, registered = _dt(f["occurred_at"]), _dt(f["registered_at"])
            num, year = f["fir_no"].split("/")[2], f["fir_no"].split("/")[1]
            station = ps[f["ps_code"]]["ps_name"]
            comp = next((persons[p["person_id"]] for p in parties[f["fir_no"]] if p["party_role"] == "Complainant"), None)
            accused = next((persons[p["person_id"]] for p in parties[f["fir_no"]] if p["party_role"] == "Accused"), None)
            injured = [persons[p["person_id"]] for p in parties[f["fir_no"]] if p["party_role"] == "Injured"]
            vs = vehicles[f["fir_no"]]
            about = {"plates": plates, "firs": [f["fir_no"]], "persons": pids}
            lines_scan = None
            if f["offence_head"] == "Motor vehicle theft":
                v = vs[0]
                plate = plates[0] if plates else plate_text.normalise(v["vehicle_no"])
                fv = self.fleet.get(plate, {})
                extra = rng.choice([
                    "Both keys of the vehicle are with me.",
                    f"The vehicle is insured.", "There is a CCTV camera at the shop opposite.",
                    "I had locked the steering. ", "My driver had parked it there in the evening."])
                who = (f"{comp['person_name']} {comp['relative_name']}, aged {comp['age']} years, {comp['residence']}"
                       + (f", Mob. {comp['phone']}" if comp and comp['phone'] else "")) if comp else "the complainant"
                written = write_plate(rng, plate)
                text = (f"FIR No. {num}/{year}, P.S. {station.replace('PS ', '')}\n"
                        f"Under section {f['act_section']}\n\n"
                        f"Statement of {who}.\n\n"
                        f"I am the owner of a {v['vehicle_desc']} bearing registration number {written}"
                        + (f" and chassis number {fv.get('chassis')}" if fv.get("chassis") and rng.random() < 0.5 else "")
                        + f". On {say_date(rng, occurred)} at {say_time(rng, occurred)} the vehicle was parked "
                        f"{at_place(f['occurrence_place'])}. When I came back after some time the vehicle was not there. "
                        f"I searched for it in the area but could not find it. {extra} Some unknown person has "
                        f"stolen my vehicle. Kindly register my report and trace the vehicle.\n\n"
                        f"Action taken by IO ({f['io_name']}): case registered on {say_date(rng, registered)}. "
                        f"Spot inspected, CCTV footage of nearby shops being collected. Vehicle details flashed "
                        f"to PCR and entered in the ANPR stolen-vehicle hotlist. Status: {f['case_status']}.")
                title = f"FIR {f['fir_no']} - theft of {v['vehicle_desc']}"
                lines_scan = [f"District: {ps[f['ps_code']]['city']}   P.S.: {station.replace('PS ', '')}   "
                              f"Year: {year}   FIR No.: {num}",
                              f"Date and time of FIR: {registered:%d/%m/%Y %H:%M}",
                              f"Occurrence: {occurred:%d/%m/%Y} at about {occurred:%H:%M}",
                              f"Place of occurrence: {f['occurrence_place']}",
                              f"Act and sections: {f['act_section']}",
                              f"Complainant: {comp['person_name'] if comp else '-'} {comp['relative_name'] if comp else ''}",
                              f"Address: {comp['residence'] if comp else '-'}",
                              f"Property stolen: {v['vehicle_desc']}",
                              f"Registration No.: {v['vehicle_no']}",
                              "Brief facts: vehicle parked by the complainant was found missing on return.",
                              f"Investigating officer: {f['io_name']}"]
            else:
                off = next((x for x in vs if x["vehicle_role"].startswith("Offending")), vs[0])
                vic = next((x for x in vs if x["vehicle_role"] == "Victim vehicle"), None)
                hurt = rng.choice(["I received injuries on my head and arm", "my wife sitting with me was injured",
                                   "my vehicle was badly damaged and I received minor injuries",
                                   "the pillion rider received serious injuries"])
                if f["offence_head"].endswith("death"):
                    hurt = "the person on the other vehicle was declared brought dead at the hospital"
                if off["vehicle_no"] == "UNKNOWN":
                    offender = f"a {off['vehicle_desc']}, which fled from the spot"
                else:
                    offender = f"a {off['vehicle_desc']} bearing number {write_plate(rng, plate_text.normalise(off['vehicle_no']) or off['vehicle_no'])}"
                mine = (f"my {vic['vehicle_desc']} number {write_plate(rng, plate_text.normalise(vic['vehicle_no']) or vic['vehicle_no'])}"
                        if vic else "my vehicle")
                who = f"{comp['person_name']} {comp['relative_name']}, aged {comp['age']}, {comp['residence']}" if comp \
                    else (f"{injured[0]['person_name']}, {injured[0]['residence']}" if injured else "the complainant")
                driver = (f" The driver of the offending vehicle, {accused['person_name']} {accused['relative_name']}, "
                          f"was apprehended at the spot.") if accused else " The driver did not stop."
                hosp = rng.choice(["AIIMS Trauma Centre", "Safdarjung Hospital", "the district hospital",
                                   "a private hospital nearby", "the civil hospital"])
                text = (f"FIR No. {num}/{year}, P.S. {station.replace('PS ', '')}\n"
                        f"Under section {f['act_section']}\n\n"
                        f"Statement of {who}.\n\n"
                        f"On {say_date(rng, occurred)} at {say_time(rng, occurred)} I was going in {mine} on "
                        f"{f['occurrence_place']} when {offender}, being driven rashly and at high speed, hit "
                        f"my vehicle. Due to the accident {hurt}.{driver}\n\n"
                        f"Action taken by IO ({f['io_name']}): MLC collected from {hosp}. Site plan prepared. "
                        f"Status: {f['case_status']}.")
                title = f"FIR {f['fir_no']} - {f['offence_head'].lower()}"
                lines_scan = [f"District: {ps[f['ps_code']]['city']}   P.S.: {station.replace('PS ', '')}   "
                              f"Year: {year}   FIR No.: {num}",
                              f"Date and time of FIR: {registered:%d/%m/%Y %H:%M}",
                              f"Occurrence: {occurred:%d/%m/%Y} at about {occurred:%H:%M}",
                              f"Place of occurrence: {f['occurrence_place']}",
                              f"Act and sections: {f['act_section']}",
                              f"Complainant: {comp['person_name'] if comp else '-'}",
                              f"Vehicles: " + "; ".join(f"{x['vehicle_no']} ({x['vehicle_role']})" for x in vs),
                              f"Brief facts: {f['offence_head']}.",
                              f"Investigating officer: {f['io_name']}"]
            self.add("police", "fir_narrative", title, registered, text, about)
            if f["fir_no"] in scan_firs and lines_scan:
                self.add("police", "fir_scan", f"FIR copy {num}/{year} - scanned", registered, None, about,
                         scan=lines_scan)
            # recovery memo / untraced report
            if f["offence_head"] == "Motor vehicle theft":
                rec = info.get("recovered_on")
                if rec:
                    rd = _dt(rec)
                    loc = rng.choice(L.LOCALITIES[info.get("city", "New Delhi")])
                    text = (f"Recovery memo in FIR No. {num}/{year}, {station}.\n"
                            f"The stolen vehicle {write_plate(rng, plates[0])} ({vs[0]['vehicle_desc']}) was found "
                            f"abandoned near {loc[3][0]}, {loc[0]} on {say_date(rng, rd)} during patrolling and "
                            f"was taken into possession. Owner informed; vehicle released on superdari after "
                            f"verification of documents. Removed from the ANPR hotlist.")
                    self.add("police", "recovery_memo", f"Recovery memo, FIR {f['fir_no']}", rd, text, about)
                elif f["case_status"] == "Untraced report filed":
                    ud = occurred + timedelta(days=rng.randint(150, 300))
                    if ud.date() < self.ref:
                        text = (f"Untraced report in FIR No. {num}/{year}, {station}, u/s {f['act_section']}.\n"
                                f"Despite best efforts the vehicle {write_plate(rng, plates[0])} could not be traced "
                                f"and no accused could be identified. Untraced report submitted before the court on "
                                f"{say_date(rng, ud)} for acceptance. The registration number remains on the "
                                f"stolen-vehicle hotlist. Copy given to the complainant for the insurance claim.")
                        self.add("police", "untraced_report", f"Untraced report, FIR {f['fir_no']}", ud, text, about)
        # ---- e-challan notices ----
        offences = {r["offence_code"]: r for r in self.q("police", "SELECT * FROM traffic_offence")}
        challans = self.q("police", "SELECT * FROM challan")
        picked = [c for c in challans if c["challan_status"] in ("Pending", "Sent to virtual court")]
        picked = rng.sample(picked, min(150, len(picked))) + rng.sample(
            [c for c in challans if c["challan_status"] not in ("Pending", "Sent to virtual court")], 70)
        for c in picked:
            truth = self.gt3["challans"][c["challan_no"]]
            mark = plate_text.normalise(c["vehicle_no"]) or c["vehicle_no"]
            owner = self.owner_name_of(mark)
            o = offences[c["offence_code"]]
            when = _dt(c["issued_at"])
            ev = (f"Evidence: ANPR camera read {c['evidence_read_id']} at {c['place']}." if c["evidence_read_id"]
                  else f"Issued by: {c['issued_by']}.")
            status = c["challan_status"] + (f" (paid on {say_date(rng, _dt(c['paid_on']))})" if c["paid_on"] else "")
            text = (f"E-CHALLAN NOTICE\nChallan No.: {c['challan_no']}    Date: {when:%d-%m-%Y %H:%M}\n"
                    f"Vehicle No.: {c['vehicle_no']}\nOwner as per registration record: {owner or 'record not found'}\n"
                    f"Offence: {o['offence_desc']} (Section {o['mv_act_section']}, Motor Vehicles Act)\n"
                    f"Place: {c['place']}\nFine: {rupees(c['fine_inr'])}\nStatus: {status}\n{ev}\n"
                    f"Pay within 60 days, failing which the challan is sent to the virtual court.")
            about = {"plates": [truth["true_plate"]] if truth.get("true_plate") else [], "challans": [c["challan_no"]]}
            self.add("police", "challan_notice", f"E-challan {c['challan_no']} - {o['offence_desc']}", when, text, about)

    # ==================================================================
    # Insurance
    # ==================================================================
    def insurance(self):
        rng = self.rng
        claims = self.q("insurance", """
            SELECT c.*, m.insured_vehicle_no, m.underwriter, m.cover_kind, m.insured_name, m.vehicle_desc,
                   m.chassis_no, h.holder_ref, ph.contact_no, s.surveyor_name, s.licence_no, s.city AS s_city
            FROM claim c JOIN motor_policy m ON m.policy_ref = c.policy_ref
            LEFT JOIN policy_holding h ON h.policy_ref = c.policy_ref
            LEFT JOIN policyholder ph ON ph.holder_ref = h.holder_ref
            LEFT JOIN surveyor s ON s.surveyor_code = c.surveyor_code""")
        photo_claims = set(c["claim_no"] for c in rng.sample(claims, min(26, len(claims))))
        scan_claims = set(c["claim_no"] for c in rng.sample(claims, min(18, len(claims))))
        for c in claims:
            truth = self.gt3["claims"][c["claim_no"]]
            plate = truth["plate"]
            about = {"plates": [plate], "claims": [c["claim_no"]], "firs": [truth["fir"]] if truth.get("fir") else [],
                     "policies": [c["policy_ref"]]}
            pid = self.gt3["current_owner"].get(plate)
            if pid:
                about["persons"] = [pid]
            loss = _dt(c["loss_date"])
            intim = _dt(c["intimated_on"]) or loss
            if c["loss_type"] == "Theft":
                account = rng.choice(["My car was stolen from outside the market. I have filed an FIR.",
                                      "Vehicle stolen from my society parking at night; police complaint lodged.",
                                      "The vehicle was parked and found missing; FIR registered."])
            elif c["loss_type"] == "Own damage - collision":
                account = rng.choice(["Another vehicle hit my car from behind at the signal.",
                                      "Collision with a speeding vehicle; front bumper and headlamp damaged.",
                                      "Hit by a car that jumped the red light; left side doors damaged.",
                                      "Minor collision while reversing in the parking lot."])
            elif c["loss_type"] == "Own damage - flood":
                account = "Car was parked in the basement which got flooded after heavy rain; engine does not start."
            elif c["loss_type"] == "Glass breakage":
                account = rng.choice(["Windscreen cracked by a stone thrown up by a truck.",
                                      "Rear glass found broken in the morning."])
            elif c["loss_type"] == "Fire":
                account = "Smoke from the bonnet followed by fire while driving; extinguished by passers-by."
            else:
                account = "Car scratched and side mirror broken by unknown persons at night."
            text = (f"CLAIM INTIMATION  {c['claim_no']}\nPolicy: {c['policy_ref']} ({c['underwriter']}, {c['cover_kind']})\n"
                    f"Insured: {c['insured_name']}   Contact: {c['contact_no'] or '-'}\n"
                    f"Vehicle: {c['insured_vehicle_no']}  {c['vehicle_desc']}\n"
                    f"Date of loss: {say_date(rng, loss)}   Intimated on: {say_date(rng, intim)}\n"
                    f"Nature of loss: {c['loss_type']}\nPlace of loss: {c['loss_location']}\n"
                    f"Police report: {c['police_report_no'] or 'not reported'}\n"
                    f"Caller's account: \"{account}\"\nSurveyor appointed: {c['surveyor_name']} ({c['licence_no']})")
            self.add("insurance", "claim_intimation", f"Claim {c['claim_no']} intimation - {c['loss_type']}", intim,
                     text, about)
            # surveyor report
            if c["claim_status"] not in ("Under survey",) and c["loss_type"] != "Theft":
                sd = intim + timedelta(days=rng.randint(1, 6))
                parts = rng.sample(["front bumper", "bonnet", "headlamp (LH)", "headlamp (RH)", "radiator grille",
                                    "left front door", "right rear door", "tail lamp", "windscreen", "side mirror",
                                    "rear bumper", "boot lid", "engine (water ingress)", "wiring harness"], 3)
                remark = rng.choice(["Damage consistent with the cause of loss reported.",
                                     "Driving licence and RC verified with originals.",
                                     "FIR copy verified." if c["police_report_no"] else "No police report; not required for this loss.",
                                     "Photographs of the damaged vehicle and its number plate taken at the workshop."])
                if c["claim_status"].startswith("Repudiated"):
                    remark = f"Recommended for repudiation: {c['claim_status'].split(' - ')[-1]}."
                assessed = c["settled_amount"] or int(c["estimate_amount"] * 0.8)
                text = (f"SURVEY REPORT  Claim {c['claim_no']}\nSurveyor: {c['surveyor_name']}, licence {c['licence_no']}\n"
                        f"Vehicle inspected at {rng.choice(['Shree Motors', 'Auto Hub Workshop', 'City Car Care', 'Om Sai Auto Works'])}, "
                        f"{c['s_city']} on {say_date(rng, sd)}.\nRegistration {write_plate(rng, plate)}, "
                        f"chassis ending {(c['chassis_no'] or '????????')[-6:]}.\nDamage observed: {', '.join(parts)}.\n"
                        f"Workshop estimate: {rupees(c['estimate_amount'])}. Assessed loss: {rupees(assessed)} "
                        f"after depreciation and policy excess.\nRemarks: {remark}")
                self.add("insurance", "surveyor_report", f"Survey report, claim {c['claim_no']}", sd, text, about)
            elif c["loss_type"] == "Theft":
                sd = intim + timedelta(days=rng.randint(3, 20))
                text = (f"INVESTIGATION NOTE  Claim {c['claim_no']} (theft)\nInvestigator: {c['surveyor_name']}\n"
                        f"Insured {c['insured_name']} met on {say_date(rng, sd)}. Both keys collected. FIR "
                        f"{c['police_report_no'] or '-'} verified at the police station. Vehicle {write_plate(rng, plate)} "
                        f"not traced so far. Untraced report from the police awaited before settlement.")
                self.add("insurance", "investigation_note", f"Theft investigation, claim {c['claim_no']}", sd, text, about)
            if c["claim_status"] == "Settled" or c["claim_status"].startswith("Repudiated"):
                cd = _dt(c["closed_on"]) or (intim + timedelta(days=30))
                if c["claim_status"] == "Settled":
                    text = (f"Dear {c['insured_name']},\nYour claim {c['claim_no']} under policy {c['policy_ref']} for "
                            f"vehicle {c['insured_vehicle_no']} has been settled for {rupees(c['settled_amount'])}. "
                            f"The amount has been transferred to your registered bank account.\n- Claims team, {c['underwriter']}")
                    kind = "settlement_letter"
                else:
                    text = (f"Dear {c['insured_name']},\nWe regret that claim {c['claim_no']} (policy {c['policy_ref']}, "
                            f"vehicle {c['insured_vehicle_no']}) cannot be admitted: {c['claim_status'].split(' - ')[-1]}.\n"
                            f"- Claims team, {c['underwriter']}")
                    kind = "repudiation_letter"
                self.add("insurance", kind, f"{kind.replace('_', ' ').capitalize()}, claim {c['claim_no']}", cd, text, about)
            if c["claim_no"] in photo_claims and plate_text.parse(plate):
                self.add("insurance", "surveyor_photo", f"Workshop photo of number plate, claim {c['claim_no']}",
                         intim + timedelta(days=2), None, about, photo=plate)
            if c["claim_no"] in scan_claims:
                self.add("insurance", "claim_form_scan", f"Claim form {c['claim_no']} - scanned", intim, None, about,
                         scan=[f"Claim No.: {c['claim_no']}      Policy No.: {c['policy_ref']}",
                               f"Name of insured: {c['insured_name']}", f"Contact: {c['contact_no'] or ''}",
                               f"Registration No.: {c['insured_vehicle_no']}", f"Make/Model: {c['vehicle_desc']}",
                               f"Date of loss: {loss:%d/%m/%Y}", f"Place of loss: {c['loss_location']}",
                               f"Cause of loss: {c['loss_type']}",
                               f"Police station / FIR: {c['police_report_no'] or 'NA'}",
                               "Declaration: the particulars given above are true to the best of my knowledge.",
                               "Signature of insured"])

    # ==================================================================
    # RTO
    # ==================================================================
    def rto(self):
        rng = self.rng
        own = self.q("rto", """SELECT o.*, w.full_name, w.relation_type, w.relative_name, w.permanent_address,
                                      v.maker, v.model_name, v.frame_serial
                               FROM ownership o JOIN owner w ON w.owner_id = o.owner_id
                               JOIN vehicle_register v ON v.registration_mark = o.registration_mark
                               ORDER BY o.registration_mark, o.owner_serial""")
        by_mark = defaultdict(list)
        for r in own:
            by_mark[r["registration_mark"]].append(r)
        owner_pid = {}
        for pid, rec in self.gt3["persons"].items():
            for oid in rec["records"].get("rto.owner", []):
                owner_pid[oid] = pid
        for mark, chain in by_mark.items():
            plate = plate_text.normalise(mark) or mark
            for prev, new in zip(chain, chain[1:]):
                d = _dt(new["owned_from"])
                text = (f"FORM 29/30 - Application for transfer of ownership\nVehicle: {mark} ({prev['maker']} "
                        f"{prev['model_name']}), chassis {prev['frame_serial']}\nTransferor (seller): {prev['full_name']} "
                        f"{prev['relation_type']} {prev['relative_name']}\nTransferee (buyer): {new['full_name']} "
                        f"{new['relation_type']} {new['relative_name']}, {new['permanent_address']}\n"
                        f"Reason: {new['transfer_reason']}\nDate of transfer: {say_date(rng, d)}\n"
                        f"Clearance: no dues certificate verified; NOC from financer "
                        f"{'attached' if rng.random() < 0.3 else 'not required'}.\nStatus: transfer approved on "
                        f"{say_date(rng, d + timedelta(days=rng.randint(5, 25)))}.")
                about = {"plates": [plate], "persons": [owner_pid.get(prev["owner_id"]), owner_pid.get(new["owner_id"])]}
                about["persons"] = [p for p in about["persons"] if p]
                self.add("rto", "transfer_application", f"Transfer of ownership, {mark}", d, text, about)
        hyps = self.q("rto", """SELECT h.*, f.financer_name, v.holder_name FROM hypothecation h
                                JOIN financer f ON f.financer_id = h.financer_id
                                JOIN vehicle_register v ON v.registration_mark = h.registration_mark
                                WHERE h.closed_on IS NOT NULL""")
        for h in rng.sample(hyps, min(140, len(hyps))):
            plate = plate_text.normalise(h["registration_mark"]) or h["registration_mark"]
            d = _dt(h["closed_on"])
            text = (f"{h['financer_name']}\nNO OBJECTION CERTIFICATE\nThe loan of {rupees(h['loan_amount'])} sanctioned "
                    f"on {say_date(rng, _dt(h['agreement_date']))} against vehicle {h['registration_mark']} has been "
                    f"repaid in full and the account closed on {say_date(rng, d)}. We have no objection to the "
                    f"removal of the hypothecation endorsement from the registration certificate.")
            self.add("rto", "hypothecation_noc", f"NOC from {h['financer_name']}, {h['registration_mark']}", d, text,
                     {"plates": [plate]})
        regs = self.q("rto", """SELECT v.*, d.office_code, d.engine_no, d.rc_valid_upto, d.rc_status, o.office_name,
                                       w.relation_type, w.relative_name, w.permanent_address
                                FROM vehicle_register v JOIN registration_detail d ON d.registration_mark = v.registration_mark
                                LEFT JOIN rto_office o ON o.office_code = d.office_code
                                LEFT JOIN ownership s ON s.registration_mark = v.registration_mark AND s.owned_until IS NULL
                                LEFT JOIN owner w ON w.owner_id = s.owner_id
                                WHERE v.holder_name IS NOT NULL""")
        for r in rng.sample(regs, 16):
            plate = plate_text.normalise(r["registration_mark"])
            self.add("rto", "rc_scan", f"Registration certificate {r['registration_mark']} - scanned",
                     r["first_reg_on"], None, {"plates": [plate], "persons": [self.gt3["current_owner"].get(plate)]},
                     scan=[f"Regn. No.: {r['registration_mark']}        Regn. date: {r['first_reg_on']}",
                           f"Registering authority: {r['office_name'] or '-'}",
                           f"Owner: {r['holder_name']}", f"{r['relation_type'] or 'S/W/D of'} {r['relative_name'] or ''}",
                           f"Address: {r['permanent_address'] or '-'}", f"Chassis No.: {r['frame_serial']}",
                           f"Engine No.: {r['engine_no']}", f"Maker: {r['maker']}    Model: {r['model_name']}",
                           f"Colour: {r['body_colour']}    Fuel: {r['fuel']}    Body: {r['body_type']}",
                           f"Registration valid up to: {r['rc_valid_upto']}"])

    # ==================================================================
    # Camera
    # ==================================================================
    def camera(self):
        rng = self.rng
        alerts = self.q("camera", """SELECT a.*, r.observed_mark, r.gantry_location, r.observed_on, r.frame_ref,
                                            r.ocr_text, r.read_score, c.camera_code, c.lane, c.measured_speed_kmh, c.direction
                                     FROM read_alert a JOIN anpr_read r ON r.read_id = a.read_id
                                     LEFT JOIN read_capture c ON c.read_id = a.read_id""")
        frames = os.path.join(self.here, "frames")
        for a in alerts:
            g = self.gt["reads"].get(str(a["read_id"]), {})
            true = g.get("true_plate")
            about = {"plates": [true] if true else [], "reads": [str(a["read_id"])]}
            if a["forwarded_ref"]:
                about["firs" if a["forwarded_ref"].startswith("FIR") else "challans"] = [a["forwarded_ref"]]
            when = _dt(a["raised_at"])
            if a["alert_kind"].startswith("Hotlist"):
                text = (f"ANPR HOTLIST ALERT {a['alert_id']}\nPlate {a['observed_mark'].strip()} matched the stolen-vehicle "
                        f"hotlist ({a['forwarded_ref']}) at {a['gantry_location']}, camera {a['camera_code']}, lane {a['lane']}, "
                        f"{a['direction']}, at {when:%d-%m-%Y %H:%M:%S}. Measured speed {a['measured_speed_kmh']} km/h. "
                        f"Read {a['read_id']}, OCR confidence {a['read_score']:.2f}. Forwarded to the PCR control room.")
                self.add("camera", "hotlist_alert", f"Hotlist alert {a['alert_id']} at {a['gantry_location']}", when,
                         text, about)
            path = os.path.join(frames, os.path.basename(a["frame_ref"] or ""))
            if a["frame_ref"] and os.path.exists(path):
                caption = (f"ANPR evidence frame for read {a['read_id']} at {a['gantry_location']}, "
                           f"{_dt(a['observed_on']):%d-%m-%Y %H:%M}. {a['alert_kind']}: {a['alert_detail']}.\n"
                           f"OCR reading: {a['ocr_text'] or a['observed_mark']}")
                self.add("camera", "evidence_photo", f"Evidence frame, read {a['read_id']}", _dt(a["observed_on"]),
                         caption, about, file_from=path)

    # ==================================================================
    # MoT
    # ==================================================================
    def mot(self):
        rng = self.rng
        fails = self.q("mot", """SELECT i.*, t.centre_name, t.city FROM inspection i JOIN test_centre t ON
                                 t.centre_code = i.centre_code WHERE i.outcome = 'Fail'""")
        defects = defaultdict(list)
        for d in self.q("mot", "SELECT * FROM inspection_defect"):
            defects[d["inspection_no"]].append(d)
        for i in fails:
            plate = plate_text.normalise(i["subject_vehicle"])
            when = _dt(i["inspected_on"])
            ds = "; ".join(f"{d['defect_text']} ({d['severity']})" for d in defects[i["inspection_no"]])
            text = (f"{i['inspection_kind'].upper()} TEST RESULT: FAIL\nInspection {i['inspection_no']} at {i['centre_name']}, "
                    f"{i['city']} on {say_date(rng, when)}\nVehicle: {i['subject_vehicle']}   Odometer: {i['odometer_km']} km\n"
                    f"Defects: {ds}\nInspector: {i['inspector']}\nThe vehicle must be rectified and re-tested; "
                    f"no certificate is issued for a failed test.")
            self.add("mot", "failed_test_slip", f"{i['inspection_kind']} failure, {i['subject_vehicle']}", when, text,
                     {"plates": [plate], "inspections": [i["inspection_no"]]})
        certs = self.q("mot", """SELECT c.*, i.subject_vehicle, i.odometer_km, t.centre_name, t.city FROM certificate c
                                 JOIN inspection i ON i.inspection_no = c.inspection_no
                                 JOIN test_centre t ON t.centre_code = i.centre_code
                                 WHERE c.certificate_kind = 'PUC'""")
        for c in rng.sample(certs, 16):
            plate = plate_text.normalise(c["subject_vehicle"])
            self.add("mot", "puc_certificate_scan", f"PUC certificate {c['certificate_no']} - scanned", c["valid_from"],
                     None, {"plates": [plate], "inspections": [c["inspection_no"]]},
                     scan=[f"Certificate No.: {c['certificate_no']}", f"Registration No.: {c['subject_vehicle']}",
                           f"Test centre: {c['centre_name']}, {c['city']}", f"Date of test: {c['valid_from']}",
                           f"Valid up to: {c['valid_until']}", f"Odometer: {c['odometer_km']} km",
                           "Result: PASS  (within the emission norms for the vehicle category)"])

    # ==================================================================
    # The web: news and social posts
    # ==================================================================
    def web(self):
        rng = self.rng
        outlets = [o for o in L.OUTLETS if o[2] == "news"]
        social = [o for o in L.OUTLETS if o[2] == "social"]
        pubs = []

        def publish(kind, outlet, handle, when, headline, text, about, distractor=False):
            rec = self.add("web", kind, headline, when, text, about, distractor=distractor)
            pubs.append({"doc_id": rec["doc_id"], "outlet_code": outlet[0], "published_at": rec["created_at"],
                         "author_handle": handle, "url_slug": "-".join(headline.lower().split()[:8]).replace(",", ""),
                         "headline": headline})

        firs = list(self.gt3["firs"].items())
        thefts = [(k, v) for k, v in firs if v["kind"] == "theft"]
        accidents = [(k, v) for k, v in firs if v["kind"] == "accident"]
        # ---- theft reports ----
        for fir_no, info in rng.sample(thefts, min(24, len(thefts))):
            plate = info["vehicles"][0]
            v = self.fleet.get(plate, {})
            occurred = _dt(info["occurred_at"])
            when = occurred + timedelta(days=rng.randint(1, 3))
            f = self.fir_rows[fir_no]
            station = f["ps_code"]
            ps_name = next((r["ps_name"] for r in self.q("police", "SELECT ps_name FROM police_station WHERE ps_code=?", station)), "the local")
            number = write_plate(rng, plate) if rng.random() < 0.45 else partial_plate(rng, plate)
            outlet = rng.choice(outlets)
            colour = (v.get("colour") or "").lower()
            headline = rng.choice([f"{colour.capitalize()} {v.get('model')} stolen from {info['place'].split(',')[-1].strip()}",
                                   f"Car theft in {info['city']}: {v.get('make')} {v.get('model')} goes missing",
                                   f"Another vehicle theft reported in {info['city']}"])
            text = (f"{info['city'].upper()}: A {colour} {v.get('make')} {v.get('model')} was stolen {from_place(info['place'])} "
                    f"on {say_date(rng, occurred)}, police said. The owner told reporters the vehicle, registration "
                    f"{number}, had been parked for a short while. An FIR has been registered at {ps_name} police "
                    f"station and CCTV footage from the area is being examined. "
                    f"{rng.choice(['Residents complained of a spate of thefts in the area.', 'Police urged residents to use steering locks.', ''])}")
            publish("news_theft", outlet, None, when, headline, text,
                    {"plates": [plate], "firs": [fir_no], "persons": info.get("persons", [])})
        # ---- accident reports ----
        for fir_no, info in rng.sample(accidents, min(24, len(accidents))):
            occurred = _dt(info["occurred_at"])
            when = occurred + timedelta(days=rng.randint(0, 2))
            vs = [self.fleet.get(p, {}) for p in info["vehicles"]]
            a = vs[0]
            other = vs[1] if len(vs) > 1 else None
            hurt = {"hurt": "two people were injured", "grievous": "a man was seriously injured",
                    "death": "a 34-year-old man died"}.get(info.get("severity"), "one person was injured")
            plates = info["vehicles"]
            mention = f" (registration {write_plate(rng, plates[0])})" if rng.random() < 0.35 else ""
            headline = rng.choice([f"Speeding {a.get('model')} rams {other.get('model') if other else 'scooter'} on {info['place'].split(',')[0]}",
                                   f"Accident {info['place'].split(',')[0]}: {hurt}"])
            text = (f"{info['city'].upper()}: {hurt.capitalize()} when a speeding {(a.get('colour') or '').lower()} "
                    f"{a.get('model')}{mention} hit {'a ' + (other.get('colour') or '').lower() + ' ' + other.get('model', '') if other else 'a two-wheeler'} "
                    f"{info['place']} on {say_date(rng, occurred)} around {say_time(rng, occurred)}. Police have registered "
                    f"a case of rash and negligent driving. {rng.choice(['The driver was arrested.', 'Traffic was affected for an hour.', 'Locals demanded a speed breaker.'])}")
            publish("news_accident", rng.choice(outlets), None, when, headline, text,
                    {"plates": plates, "firs": [fir_no]})
        # ---- hit and run: an appeal ----
        for h in self.gt3["hit_and_run"]:
            info = self.gt3["firs"][h["fir"]]
            occurred = _dt(info["occurred_at"])
            v = self.fleet.get(h["true_plate"], {})
            text = (f"Police are looking for witnesses to a hit-and-run {info['place']} on {say_date(rng, occurred)} at "
                    f"about {say_time(rng, occurred)}. The vehicle, a {(v.get('colour') or '').lower()} {v.get('model')}, "
                    f"fled towards {h['gantry']}. A witness noted the number as {h['partial']}. Anyone with information "
                    f"may contact the police station.")
            publish("news_appeal", rng.choice(outlets), None, occurred + timedelta(days=1),
                    f"Hit-and-run near {h['gantry']}: police seek witnesses", text,
                    {"firs": [h["fir"]], "plates": [h["true_plate"]]})
        # ---- social: wrong challans (camera misreads) ----
        for c in self.gt3["conflicts"]:
            if c["kind"] != "challan_to_misread_plate":
                continue
            ch = self.q("police", "SELECT * FROM challan WHERE challan_no=?", c["challan"])[0]
            when = _dt(ch["issued_at"]) + timedelta(days=rng.randint(2, 9))
            written = c["written"]
            owner = self.owner_name_of(written)
            if owner:
                text = (f"{rng.choice(['@metro_traffic_cell', '@safe_roads_now'])} got challan {ch['challan_no']} for over-speeding at "
                        f"{ch['place']} on {say_date(rng, _dt(ch['issued_at']))} for my car {write_plate(rng, written, True)}. "
                        f"I was not even in that city that day! Your camera has read the number wrong. #WrongChallan")
                about = {"plates": [written, c["true_plate"]], "challans": [ch["challan_no"]]}
            else:
                text = (f"Funny: the e-challan site shows challan {ch['challan_no']} at {ch['place']} against number "
                        f"{written}, which does not exist. Probably a camera misread of {partial_plate(rng, c['true_plate'])}.")
                about = {"plates": [c["true_plate"]], "challans": [ch["challan_no"]]}
            publish("social_post", rng.choice(social), rng.choice(L.HANDLES), when, "Wrong challan", text, about)
        # ---- social: a challan paid but still shown as pending (paid ones only) ----
        paid = self.q("police", "SELECT * FROM challan WHERE challan_status='Paid' ORDER BY issued_at")
        for ch in rng.sample(paid, 10):
            truth = self.gt3["challans"][ch["challan_no"]]
            when = _dt(ch["paid_on"]) + timedelta(days=rng.randint(10, 40))
            if when.date() >= self.ref:
                continue
            text = (f"Paid challan {ch['challan_no']} for {write_plate(rng, truth['true_plate'], True)} on "
                    f"{say_date(rng, _dt(ch['paid_on']))} but the portal still says pending. Who do I talk to?")
            publish("social_post", rng.choice(social), rng.choice(L.HANDLES), when, "Challan still pending after payment",
                    text, {"plates": [truth["true_plate"]], "challans": [ch["challan_no"]]})
        # ---- social: sightings of stolen vehicles, near a real read after the theft ----
        seen = [c for c in self.gt3["conflicts"] if c["kind"] == "seen_after_theft"]
        for c in rng.sample(seen, min(16, len(seen))):
            when = _dt(c["observed_on"]) + timedelta(minutes=rng.randint(20, 300))
            v = self.fleet.get(c["plate"], {})
            read = self.q("camera", "SELECT gantry_location FROM anpr_read WHERE read_id=?", c["read_id"])[0]
            number = write_plate(rng, c["plate"], True) if rng.random() < 0.6 else partial_plate(rng, c["plate"])
            text = rng.choice([
                f"Saw a {(v.get('colour') or '').lower()} {v.get('model')} {number} near {read['gantry_location']} today. "
                f"Isn't this the one reported stolen? Someone tell the police.",
                f"The stolen {v.get('model')} from the news ({number}) just went past me at {read['gantry_location']}!"])
            publish("social_post", rng.choice(social), rng.choice(L.HANDLES), when, "Stolen car sighting", text,
                    {"plates": [c["plate"]], "firs": [c["fir"]], "reads": [str(c["read_id"])]})
        # ---- social: owners sharing their theft ----
        for fir_no, info in rng.sample(thefts, min(10, len(thefts))):
            occurred = _dt(info["occurred_at"])
            v = self.fleet.get(info["vehicles"][0], {})
            text = (f"My {(v.get('colour') or '').lower()} {v.get('model')} {write_plate(rng, info['vehicles'][0], True)} was "
                    f"stolen {from_place(info['place'])} last night. FIR filed. Please share and DM if you see it. #stolencar")
            publish("social_post", rng.choice(social), rng.choice(L.HANDLES), occurred + timedelta(hours=rng.randint(8, 30)),
                    "Car stolen, please share", text, {"plates": info["vehicles"], "firs": [fir_no],
                                                        "persons": info.get("persons", [])})
        # ---- distractors: about places and models, not about any one vehicle ----
        gantries = list(L.GANTRY_META)
        models = sorted({v["model"] for v in self.fleet.values()})
        for _ in range(55):
            g = rng.choice(gantries)
            meta = L.GANTRY_META[g]
            city = meta[2]
            loc = rng.choice(L.LOCALITIES[city])
            day = self.ref - timedelta(days=rng.randint(1, 600))
            kind = rng.choice(["drive", "jam", "camera", "pothole", "closure", "advice", "model"])
            if kind == "drive":
                n = rng.randint(300, 2500)
                headline = f"{n} challans issued in a week-long drive against over-speeding on {meta[1]}"
                text = (f"Traffic police issued {n} challans for over-speeding and {rng.randint(50, 400)} for red-light "
                        f"jumping on {meta[1]} near {g} during a special drive. Most violations were recorded by ANPR cameras.")
            elif kind == "jam":
                headline = f"Long jam on {meta[1]} near {g}"
                text = f"Commuters were stuck for over an hour on {meta[1]} near {g} after a truck broke down. Traffic moved slowly till late evening."
            elif kind == "camera":
                headline = f"New speed cameras at {g}"
                text = f"Speed limit at {g} is {meta[3]} km/h and the new cameras will issue e-challans automatically, officials said."
            elif kind == "pothole":
                headline = f"Potholes on {rng.choice(loc[4])} in {loc[0]}"
                text = f"Residents of {loc[0]}, {city} complained about potholes near {rng.choice(loc[3])} that cause accidents every night."
            elif kind == "closure":
                headline = f"{rng.choice(loc[4])} closed for repairs"
                text = f"A stretch of {rng.choice(loc[4])} near {rng.choice(loc[3])} in {loc[0]} will remain closed for two weeks."
            elif kind == "advice":
                headline = "How to check pending challans on your vehicle"
                text = "Enter your vehicle number and chassis number on the e-challan portal to see pending challans. Paid challans may take a few days to update."
            else:
                m = rng.choice(models)
                headline = f"Why the {m} is a favourite of car thieves"
                text = (f"Police data shows the {m} is among the most stolen models in {city}. Experts advise GPS trackers "
                        f"and steering locks; thefts are common from market parking near {rng.choice(loc[3])}.")
            if rng.random() < 0.5:
                publish("news_general", rng.choice(outlets), None, day, headline, text, {}, distractor=True)
            else:
                publish("social_post", rng.choice(social), rng.choice(L.HANDLES), day, headline,
                        text if len(text) < 200 else text[:200], {}, distractor=True)
        self.publications = pubs

    # ==================================================================
    def render_scans(self):
        jobs = []
        for s in self.scans:
            d = os.path.join(self.out_dir, s["node"], "files")
            os.makedirs(d, exist_ok=True)
            ext = "pdf" if s["kind"] == "page" else "jpg"
            jobs.append(dict(s, path=os.path.join(d, f"{s['doc_id']}.{ext}")))
        if not jobs:
            return
        if self.verbose:
            print(f"  rendering and OCR-reading {len(jobs)} scans and photos ({self.workers} workers)...")
        results = {}
        if self.workers > 1:
            with ProcessPoolExecutor(self.workers, initializer=_ocr_init) as ex:
                for doc_id, text, conf in ex.map(_ocr_job, jobs, chunksize=2):
                    results[doc_id] = (text, conf)
        else:
            _ocr_init()
            for job in jobs:
                doc_id, text, conf = _ocr_job(job)
                results[doc_id] = (text, conf)
        for node in NODES:
            for rec in self.docs[node]:
                if rec["doc_id"] in results:
                    text, conf = results[rec["doc_id"]]
                    if rec["kind"] == "surveyor_photo":
                        text = f"{rec['title']}\nOCR of the photographed plate: {text}"
                    rec["text"], rec["ocr_conf"] = text, conf

    def write(self):
        for node in NODES:
            d = os.path.join(self.out_dir, node)
            os.makedirs(os.path.join(d, "files"), exist_ok=True)
            with open(os.path.join(d, "catalog.jsonl"), "w", encoding="utf-8") as fh:
                for rec in self.docs[node]:
                    if rec.get("_copy"):
                        shutil.copy2(rec.pop("_copy"), os.path.join(d, rec["file"]))
                    elif rec["mime"] == "text/plain":
                        with open(os.path.join(d, rec["file"]), "w", encoding="utf-8") as out:
                            out.write(rec["text"] or "")
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            doc_index.build(d, verbose=self.verbose)

    def web_db(self):
        """The web node's structured side: outlets and publication metadata."""
        path = os.path.join(self.here, "web.db")
        if os.path.exists(path):
            os.remove(path)
        con = sqlite3.connect(path)
        con.executescript("""
            CREATE TABLE outlet (outlet_code VARCHAR PRIMARY KEY, outlet_name VARCHAR NOT NULL,
                                 outlet_kind VARCHAR, city VARCHAR);
            CREATE TABLE publication (doc_id VARCHAR PRIMARY KEY,
                                      outlet_code VARCHAR NOT NULL REFERENCES outlet(outlet_code),
                                      published_at DATETIME, author_handle VARCHAR, url_slug VARCHAR,
                                      headline VARCHAR);
            CREATE INDEX p3_ix_pub_outlet ON publication(outlet_code);""")
        con.executemany("INSERT INTO outlet VALUES (?,?,?,?)", L.OUTLETS)
        con.executemany("INSERT INTO publication VALUES (?,?,?,?,?,?)",
                        [(p["doc_id"], p["outlet_code"], p["published_at"], p["author_handle"], p["url_slug"],
                          p["headline"]) for p in self.publications])
        con.commit()
        con.close()

    def run(self):
        if self.verbose:
            print(f"Phase 3 corpus -> {self.out_dir}")
        shutil.rmtree(self.out_dir, ignore_errors=True)
        self.police()
        self.insurance()
        self.rto()
        self.camera()
        self.mot()
        self.web()
        self.render_scans()
        self.write()
        self.web_db()
        with open(os.path.join(self.here, "gt_phase3.json")) as fh:
            gt3 = json.load(fh)
        gt3["docs"] = self.truth
        with open(os.path.join(self.here, "gt_phase3.json"), "w") as fh:
            json.dump(gt3, fh, indent=1, default=str)
        if self.verbose:
            for node in NODES:
                kinds = defaultdict(int)
                for r in self.docs[node]:
                    kinds[r["kind"]] += 1
                print(f"  {node:<10} {len(self.docs[node]):>4} documents: " +
                      ", ".join(f"{k} {v}" for k, v in sorted(kinds.items())))
        for con in self.db.values():
            con.close()


def main(argv=None):
    Corpus().run()


if __name__ == "__main__":
    main()
