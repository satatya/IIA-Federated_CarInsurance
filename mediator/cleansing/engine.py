"""
Cleansing engine: find every anomaly in the recorded data and repair it.

The engine uses two kinds of evidence:

- the image evidence stored with each camera read: four OCR passes over the
  plate crop
- the context around a record: what the camera saw (colour, make, model,
  type), the register's particulars, owner names, chassis numbers, and how far
  a vehicle could have travelled between two sightings

It is declarative. For every record it works out the state the evidence
supports (the desired state) and compares it with what is recorded. An issue
is the difference:

- Applying an issue writes the desired state, so a re-scan finds nothing
  more to do.
- Inserting, deleting or modifying a record changes the evidence, so the next
  scan raises exactly the issues the change causes.

Decisions:

    AUTO     the evidence is decisive, above the trained probability band
    REVIEW   a person chooses from ranked options; the choice is remembered
             while the evidence behind it is unchanged
    FINDING  a fact about the world, not an error in the data (a policy held
             for a vehicle the RTO never registered)

| Code | Anomaly |
|---|---|
| A1 | camera plate misread |
| A2 | read that matches no registered vehicle (an unregistered vehicle, or unreadable) |
| A3 | context conflict: cloned plate, or a repaint the register missed |
| A4 | agency plate that matches no registered vehicle |
| A5 | format anomaly (case, padding, separators) |
| A6 | invalid value (inverted dates, status label contradicting the dates) |
| A7 | duplicate record |
| A8 | cross-source particulars disagree (owner, description, chassis, colour) |
| A9 | stale correction: an earlier decision the register no longer supports |
"""
from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from collections import Counter, defaultdict
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

import catalog
from matching import context, plate_text
from matching.index import PlateIndex
from matching.resolver import AgencyRecord, Read
from matching.scorer import BAND_ABSTAIN, BAND_AUTO, BAND_REVIEW
from matching.service import MatchService, registry_from_rows
from source_gateway import SourceGateway, SourceUnavailable

from .audit import AuditLog

AS_RECORDED, CORRECTED, CONFIRMED = "as_recorded", "corrected", "confirmed"
JUNK, UNREGISTERED, CLONE = "unreadable", "unregistered", "clone_suspect"
STATUSES = (AS_RECORDED, CORRECTED, CONFIRMED, JUNK, UNREGISTERED, CLONE)
ATTRIBUTED = (AS_RECORDED, CORRECTED, CONFIRMED)

AUTO, REVIEW, FINDING = "AUTO", "REVIEW", "FINDING"

CODES = {
    "A1": "Camera plate misread",
    "A2": "Read matches no registered vehicle",
    "A3": "Context conflict (clone or repaint)",
    "A4": "Agency plate matches no registered vehicle",
    "A5": "Format anomaly",
    "A6": "Invalid value",
    "A7": "Duplicate record",
    "A8": "Cross-source particulars disagree",
    "A9": "Stale correction",
}

AGENCIES = ("rto", "insurance", "police", "camera")

# owner names: at or above AUTO_NAME the policyholder is the registered keeper
# written another way (measured: true variants >= 0.81, different people p99 0.75)
AUTO_NAME, REVIEW_NAME = 0.80, 0.65
# repaints: prior that a register colour is stale, and the posterior bands
REPAINT_PRIOR, REPAINT_AUTO, REPAINT_REVIEW = 0.03, 0.95, 0.60
# an agency record of the colour is right this often
RECORD_COLOUR_RELIABILITY = 0.90


# ======================================================================
# Small helpers
# ======================================================================

def _fp(*parts) -> str:
    return hashlib.sha1(json.dumps(parts, default=str, sort_keys=True).encode()).hexdigest()[:16]


def _iid(source: str, key: Any, group: str) -> str:
    return hashlib.sha1(f"{source}|{key}|{group}".encode()).hexdigest()[:12]


def _as_date(v) -> Optional[date]:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v)[:10]
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def _row_fp(row: Dict) -> str:
    return _fp({k: v for k, v in row.items() if not k.startswith("_")})


def house_style(values) -> str:
    """The way an agency usually writes a plate, learned from its own data."""
    bases = Counter(plate_text.pattern_class(v).split("+")[0] for v in values if v)
    return bases.most_common(1)[0][0] if bases else "compact"


def styled(mark: str, style: str) -> str:
    return plate_text.format_as(mark, style) if plate_text.parse(mark) else mark


def _vehicle_text(make, model) -> str:
    return " ".join(x for x in (make, model) if x and str(x).upper() != "UNKNOWN") or "unknown vehicle"


def _a(text: str) -> str:
    """'a' or 'an' before a word, for the explanations a person reads aloud."""
    return f"an {text}" if str(text)[:1].upper() in "AEIOU" else f"a {text}"


def _pr(p: float, band: float) -> str:
    """A probability printed precisely enough not to look equal to the band it missed (0.977, not 0.98)."""
    return f"{p:.2f}" if f"{p:.2f}" != f"{band:.2f}" else f"{p:.3f}"


def _n(count: int, noun: str, plural: str = None) -> str:
    return f"{count} {noun if count == 1 else (plural or noun + 's')}"


def _recommend(issue: Dict) -> Optional[str]:
    """
    The option a reviewer would most likely choose, which the UI highlights.

    It is the most probable option where the options carry probabilities, and
    otherwise the one that changes least: a review exists because the evidence
    was not enough to change the record unseen.
    """
    opts = issue.get("options") or []
    if not opts:
        return None
    ids = [o["id"] for o in opts]
    ev = issue.get("evidence") or {}
    p_none = ev.get("none_probability")
    keep = "keep" if "keep" in ids else ids[-1]
    plates = [(o["probability"], o["id"]) for o in opts
              if o["id"].startswith("plate:") and o.get("probability") is not None]
    best = max(plates) if plates else (0.0, None)
    if issue["source"] == "camera":
        if ids[0] == "clone":
            return "clone"                      # make and colour both contradict the register
        # a vehicle only when it is more likely right than wrong; "not registered"
        # only when that is; otherwise the record stays as the camera read it
        if best[0] >= 0.5:
            return best[1]
        if (p_none or 0) >= 0.5:
            return "unregistered" if "unregistered" in ids else ("unreadable" if "unreadable" in ids else keep)
        return keep
    if issue["group"] == "plate":
        return best[1] if best[0] >= 0.5 else keep
    if issue["group"] == "colour":
        p = (ev.get("posterior") or {}).get("posterior") if isinstance(ev.get("posterior"), dict) else ev.get("posterior")
        return "apply" if (p or 0) >= 0.5 and "apply" in ids else ("keep" if "keep" in ids else ids[0])
    # a holder's name, a chassis or a label in review: true name variants score at or
    # above AUTO_NAME, so below it the safer reading is a different holder
    return "keep" if "keep" in ids else ids[0]


# ======================================================================
# The engine
# ======================================================================

class CleansingEngine:
    def __init__(self, gateway: SourceGateway, service: MatchService, audit: AuditLog):
        self.gw = gateway
        self.svc = service
        self.audit = audit
        self.tables: Dict[str, List[Dict]] = {}
        self.versions: Dict[str, str] = {}
        self.unavailable: Dict[str, str] = {}
        self.read_cache: Dict[Any, Dict] = {}
        self.last: Optional[Dict] = None
        self.attribution: Dict[str, List[Dict]] = {}
        self.believed_colour: Dict[str, Tuple[Optional[str], float]] = {}
        self._lock = threading.RLock()
        self.cache_stats = Counter()
        # Called before each camera read is resolved. The start-up warm-up sets it
        # to step aside while someone is waiting for a page (see PartB.warm_up).
        self.pace = None

    # ------------------------------------------------------------------
    # Keeping in step with the sources
    # ------------------------------------------------------------------
    def refresh(self, sources=AGENCIES) -> Dict:
        """Reload every source whose data version moved. Cheap when nothing changed:
        one version probe per source, all in parallel (a stat() for a local file, a
        /health call for a node)."""
        from concurrent.futures import ThreadPoolExecutor
        srcs = [s for s in sources if self.gw.table(s)]
        versions, errors = {}, {}
        if srcs:
            with ThreadPoolExecutor(max_workers=len(srcs), thread_name_prefix="version") as pool:
                futures = {s: pool.submit(self.gw.version, s) for s in srcs}
                for s, f in futures.items():
                    try:
                        versions[s] = f.result()
                    except SourceUnavailable as exc:
                        errors[s] = str(exc)
        changed = {}
        with self._lock:
            self.unavailable.update(errors)
            for s, v in versions.items():
                try:
                    if v != self.versions.get(s) or s not in self.tables:
                        self.tables[s] = self.gw.global_rows(s)
                        self.versions[s] = v
                        changed[s] = len(self.tables[s])
                    self.unavailable.pop(s, None)
                except SourceUnavailable as exc:
                    self.unavailable[s] = str(exc)
            if "rto" in changed:
                diff = self.svc.set_registry(registry_from_rows(self.tables["rto"]))
                dropped = self._invalidate(diff)
                changed["registry_diff"] = {k: len(v) for k, v in diff.items()}
                changed["reads_to_re_resolve"] = dropped
        return changed

    def _invalidate(self, diff) -> int:
        """Forget only the read resolutions a register change can affect."""
        if not self.read_cache:
            return 0
        touched = set(diff["removed"]) | set(diff["changed"])
        added = PlateIndex(diff["added"]) if diff["added"] else None
        dropped = 0
        for k, e in list(self.read_cache.items()):
            hit = bool(e["cands"] & touched)
            if not hit and added is not None:
                cands, _ = added.candidates(e["hyps"])
                hit = any(ch & {"exact", "lookalike", "qgram"} for ch in cands.values())
            if hit:
                del self.read_cache[k]
                dropped += 1
        return dropped

    # ------------------------------------------------------------------
    # Scan
    # ------------------------------------------------------------------
    def scan(self) -> Dict:
        with self._lock:
            t0 = time.time()
            refreshed = self.refresh()
            decisions = self.audit.decisions()
            self.cache_stats = Counter()
            issues: List[Dict] = []
            # A source that cannot be reached is not checked: its last copy may be stale, and
            # a fix could not be written anyway. Without the register nothing is checked,
            # because every check compares a record with it.
            withheld = {}
            if "rto" in self.unavailable:
                withheld = {s: "the register (RTO) is unreachable, and every check compares a record with it"
                            for s in AGENCIES if s in self.tables}
            else:
                if "camera" in self.tables and "camera" not in self.unavailable:
                    issues += self._camera(decisions)
                if "rto" in self.tables:
                    issues += self._rto(decisions)
                for s, detect in (("insurance", self._insurance), ("police", self._police)):
                    if s in self.unavailable:
                        withheld[s] = f"{s} is unreachable, so its records were not checked"
                    elif s in self.tables:
                        issues += detect(decisions)

            open_, acknowledged = [], []
            for i in issues:
                d = decisions.get(i["id"])
                if d and (d.get("choice") or {}).get("id") == "keep" and d["fingerprint"] == i["fingerprint"]:
                    i["status"] = "acknowledged"
                    acknowledged.append(i)
                else:
                    i["status"] = "open"
                    open_.append(i)
            anomalies = [i for i in open_ if i["severity"] == "anomaly"]
            findings = [i for i in open_ if i["severity"] == "finding"]
            by = lambda f, xs: dict(Counter(f(i) for i in xs))          # noqa: E731
            self.last = {
                "scanned_at": datetime.now().isoformat(timespec="seconds"),
                "seconds": round(time.time() - t0, 2),
                "refreshed": refreshed,
                "unavailable": dict(self.unavailable),
                "records": {s: len(self.tables.get(s, [])) for s in AGENCIES},
                "summary": {
                    "withheld": withheld,
                    "open_anomalies": len(anomalies),
                    "open_findings": len(findings),
                    "acknowledged": len(acknowledged),
                    "auto_fixable": sum(1 for i in open_ if i["decision"] == AUTO),
                    "needs_review": sum(1 for i in open_ if i["decision"] == REVIEW),
                    "by_code": by(lambda i: i["code"], open_),
                    "by_source": by(lambda i: i["source"], open_),
                    "by_decision": by(lambda i: i["decision"], open_),
                },
                "resolution_cache": dict(self.cache_stats),
                "issues": open_,
                "acknowledged": acknowledged,
            }
            return self.last

    # ------------------------------------------------------------------
    # Camera reads (A1, A2, A3 clones, A5 padding, A9)
    # ------------------------------------------------------------------
    def _read_of(self, r: Dict) -> Read:
        texts = []
        ev = r.get("ocr_evidence")
        try:
            data = json.loads(ev) if isinstance(ev, str) else ev
        except (TypeError, ValueError):
            data = None
        for p in (data or {}).get("passes", []) if isinstance(data, dict) else []:
            if p.get("text"):
                texts.append((p["text"], max(float(p.get("confidence") or 0), 0.05), p.get("pass", "ocr")))
        if not texts and r.get("raw_ocr_text"):
            texts.append((str(r["raw_ocr_text"]), max(float(r.get("read_quality") or 0.5), 0.05), "recorded-ocr"))
        if not texts and r.get("vehicle_mark"):
            texts.append((str(r["vehicle_mark"]), 0.5, "recorded"))
        return Read(texts=texts, seen_colour=r.get("colour"), seen_make=r.get("make"),
                    seen_model=r.get("model"), seen_type=r.get("vehicle_category"),
                    read_score=r.get("read_quality"), gantry=r.get("sighting_place"),
                    when=str(r.get("sighting_time")) if r.get("sighting_time") else None,
                    read_id=r.get("_key"))

    def resolution(self, r: Dict) -> Dict:
        """The matcher's answer for one camera row, cached on its evidence."""
        inputs = [r.get("ocr_evidence"), r.get("raw_ocr_text"), r.get("colour"), r.get("make"),
                  r.get("model"), r.get("vehicle_category"), r.get("read_quality")]
        if not r.get("ocr_evidence") and not r.get("raw_ocr_text"):
            inputs.append(r.get("vehicle_mark"))
        fp = _fp(*inputs)
        e = self.read_cache.get(r["_key"])
        if e and e["fp"] == fp:
            self.cache_stats["cached"] += 1
            return e
        self.cache_stats["resolved"] += 1
        res = self.svc.resolve_read(self._read_of(r), top_n=5)
        hyps = [h["mark"] for h in res["hypotheses"]]
        e = {"fp": fp, "res": res, "hyps": hyps,
             "cands": set(res.get("candidate_plates") or [c["plate"] for c in res["candidates"]]),
             "valid_hyp": next((h["mark"] for h in res["hypotheses"] if h.get("valid")), None)}
        self.read_cache[r["_key"]] = e
        return e

    def _choice_valid(self, choice: Dict) -> bool:
        mark = choice.get("mark")
        if choice.get("status") in ATTRIBUTED and choice.get("id", "").startswith("plate:"):
            return plate_text.normalise(mark) in self.svc.registry
        return True

    def _camera(self, decisions) -> List[Dict]:
        rows = self.tables["camera"]
        mark_col = self.gw.column("camera", "vehicle_mark")
        status_col = self.gw.column("camera", "quality_status")
        desired = {}
        for r in rows:
            if self.pace:
                self.pace()
            desired[r["_key"]] = self._desired_read(r, decisions, has_status=bool(status_col))
        self._clones(desired, decisions)

        # who was seen, for the other detectors
        self.attribution = defaultdict(list)
        for d in desired.values():
            if d["want_status"] in ATTRIBUTED and d["decision"] != REVIEW:
                p = plate_text.normalise(d["mark"])
                if p in self.svc.registry:
                    self.attribution[p].append(d["row"])

        issues = []
        for d in desired.values():
            issue = self._read_issue(d, mark_col, status_col)
            if issue:
                issues.append(issue)
        return issues

    def _desired_read(self, r: Dict, decisions, has_status: bool) -> Dict:
        e = self.resolution(r)
        res = e["res"]
        rec_raw = r.get("vehicle_mark")
        rec = plate_text.normalise(rec_raw)
        status = (r.get("quality_status") or AS_RECORDED) if has_status else AS_RECORDED
        iid = _iid("camera", r["_key"], "read")
        d = {"row": r, "key": r["_key"], "e": e, "res": res, "rec_raw": rec_raw, "rec": rec,
             "status": status, "iid": iid, "mark": rec_raw, "want_status": status,
             "decision": None, "codes": [], "probability": None, "options": [], "why": "",
             "severity": "anomaly"}
        dec = decisions.get(iid)
        if dec and dec["fingerprint"] == e["fp"] and dec.get("choice") and self._choice_valid(dec["choice"]):
            ch = dec["choice"]
            d.update(mark=ch.get("mark", rec_raw), want_status=ch.get("status", status), decision="DECIDED",
                     why=f"reviewer chose: {ch.get('label', ch.get('id'))}")
            if d["mark"] != rec_raw or d["want_status"] != status:
                d["codes"].append("A9")
            return d

        band = res["decision"]
        if band == BAND_AUTO:
            target = res["best"]
            d["mark"] = target
            d["decision"], d["probability"] = AUTO, res["best_probability"]
            if rec == target:
                d["want_status"] = status if status in (CORRECTED, CONFIRMED) else AS_RECORDED
                if rec_raw != target:
                    d["codes"].append("A5")
            else:
                d["want_status"] = CORRECTED
                d["codes"].append("A9" if status in (CORRECTED, CONFIRMED) else "A1")
            if status in (JUNK, UNREGISTERED, CLONE):
                d["codes"].append("A9")
        elif band == BAND_ABSTAIN and rec in self.svc.registry and res["candidates"] \
                and res["candidates"][0]["plate"] == rec:
            # The plate was read exactly and it is registered, yet the vehicle seen is not
            # the one registered (make, model or colour contradict it). Not an unregistered
            # vehicle: a cloned plate, or the camera misjudged the vehicle. The clone test
            # below decides between them, or a person does.
            d["decision"], d["probability"] = REVIEW, res["best_probability"]
            d["codes"].append("A3")
            d["options"] = self._read_options(d)
        elif band == BAND_ABSTAIN:
            # No registered vehicle is the likely source. The recorded text stays as the
            # camera read it (only stray spaces and case are cleaned): rewriting it to a
            # grammar-repaired guess would put a plate nobody saw into the record.
            d["decision"], d["probability"] = AUTO, res["none_probability"]
            d["mark"] = rec or rec_raw
            if (rec and plate_text.is_valid(rec)) or e["valid_hyp"]:
                # a real plate, if one slightly misread ('UP25EUI6087': no series has an I),
                # that no register holds: an unregistered vehicle on the road
                d["want_status"], d["severity"] = UNREGISTERED, "finding"
            else:
                d["want_status"] = JUNK
            d["codes"].append("A9" if status in (CORRECTED, CONFIRMED) else "A2")
        else:
            d["decision"], d["probability"] = REVIEW, res["best_probability"]
            top = res["candidates"][0]["plate"] if res["candidates"] else None
            d["codes"].append("A1" if top and top != rec else "A3")
            d["options"] = self._read_options(d)
        return d

    def _read_options(self, d) -> List[Dict]:
        res, rec, rec_raw = d["res"], d["rec"], d["rec_raw"]
        opts = []
        for c in res["candidates"][:3]:
            v = c["vehicle"]
            opts.append({"id": f"plate:{c['plate']}", "label": f"It is {c['plate']} "
                         f"({_vehicle_text(v.get('colour'), v.get('model'))})",
                         "probability": c["probability"], "mark": c["plate"], "status": CONFIRMED})
        valid = rec if (rec and plate_text.is_valid(rec)) else d["e"]["valid_hyp"]
        if rec and rec in self.svc.registry:
            opts.append({"id": "clone", "label": f"Another vehicle using {rec} (cloned plate)",
                         "mark": rec, "status": CLONE})
        if valid and valid not in self.svc.registry:
            opts.append({"id": "unregistered", "label": f"Unregistered vehicle {valid}",
                         "probability": res["none_probability"], "mark": valid, "status": UNREGISTERED})
        opts.append({"id": "unreadable", "label": "Not a readable plate (quarantine)",
                     "mark": rec or rec_raw, "status": JUNK})
        opts.append({"id": "keep", "label": "Keep as recorded", "mark": rec_raw, "status": d["status"]})
        return opts

    def _clones(self, desired: Dict, decisions):
        """
        A3: one plate, two vehicles.

        - Strong evidence: an impossible journey between two sightings, where
          one of the pair contradicts the register's make or colour and the
          other does not.
        - Also strong: two or more sightings that contradict the register's
          make and agree with each other on colour or make.
        - Once the other vehicle has a profile, any sighting matching it joins.
        - A lone sighting that contradicts both make and colour goes to review.
        """
        by_plate = defaultdict(list)
        for d in desired.values():
            if d["decision"] in (AUTO, "DECIDED") and d["want_status"] in ATTRIBUTED + (CLONE,):
                p = plate_text.normalise(d["mark"])
                if p in self.svc.registry:
                    by_plate[p].append(d)
            elif (d["decision"] == REVIEW and d["rec"] in self.svc.registry and d["res"]["candidates"]
                  and d["res"]["candidates"][0]["plate"] == d["rec"]):
                # The plate was read exactly and only the vehicle is in doubt: the
                # sighting a cloned plate produces. It takes part in the clone test,
                # or a clone's sightings would wait in review while the register's
                # colour was "corrected" to the clone's.
                by_plate[d["rec"]].append(d)
        for plate, ds in by_plate.items():
            v = self.svc.registry[plate]
            reg_mm = (v.get("make_canonical"), v.get("model_canonical"))
            reg_colour = v.get("colour")

            def conflicts(seen, colour):
                return bool(seen and colour and seen != colour
                            and self.svc.colour.log_likelihood(seen, colour) < -1.0)
            for d in ds:
                r = d["row"]
                d["seen_mm"] = context.parse_vehicle(r.get("model"), make_hint=r.get("make"))
                d["seen_colour"] = context.colour_family(r.get("colour"))
                agree = context.model_agreement(d["seen_mm"], reg_mm)
                d["make_conflict"] = agree is not None and agree == 0.0
                d["colour_conflict"] = conflicts(d["seen_colour"], reg_colour)
                # how well this sighting fits the registered vehicle (higher = better)
                d["fit"] = (0 if d["make_conflict"] else (1 if agree is None else 2)) + \
                           (0 if d["colour_conflict"] else 1)
            if not any(d["make_conflict"] or d["colour_conflict"] for d in ds):
                continue
            timeline = sorted(ds, key=lambda d: str(d["row"].get("sighting_time")))
            strong, journeys = {}, []
            for a, b in zip(timeline, timeline[1:]):
                ok, km, kmh = context.travel_feasible(a["row"].get("sighting_place"), a["row"].get("sighting_time"),
                                                      b["row"].get("sighting_place"), b["row"].get("sighting_time"))
                if ok:
                    continue
                j = {"from": a["row"].get("sighting_place"), "at": str(a["row"].get("sighting_time")),
                     "to": b["row"].get("sighting_place"), "then": str(b["row"].get("sighting_time")),
                     "km": km, "implied_kmh": kmh}
                journeys.append(j)
                odd = a if a["fit"] < b["fit"] else (b if b["fit"] < a["fit"] else None)
                if odd is not None and (odd["make_conflict"] or odd["colour_conflict"]):
                    strong[odd["key"]] = j
            conflicting = [d for d in ds if d["make_conflict"]]
            makes = Counter(d["seen_mm"][0] for d in conflicting if d["seen_mm"][0])
            colours = Counter(d["seen_colour"] for d in conflicting if d["seen_colour"] and d["colour_conflict"])
            for d in conflicting:
                if makes.get(d["seen_mm"][0], 0) >= 2 or colours.get(d["seen_colour"], 0) >= 2:
                    strong.setdefault(d["key"], None)
            profile_makes = {d["seen_mm"][0] for d in ds if d["key"] in strong and d["seen_mm"][0]}
            profile_colours = {d["seen_colour"] for d in ds if d["key"] in strong and d["seen_colour"]
                               and d["colour_conflict"]}
            for d in conflicting:
                if d["key"] not in strong and (d["seen_mm"][0] in profile_makes or d["seen_colour"] in profile_colours):
                    strong[d["key"]] = None
            # judge the remaining colour conflicts against the colour the vehicle most
            # likely has now (a repaint is not a clone), using the sightings not yet
            # explained as a second vehicle
            believed = self.colour_posterior(plate, [d["row"] for d in ds if d["key"] not in strong])["best"]
            for d in ds:
                d["colour_conflict"] = conflicts(d["seen_colour"], believed or reg_colour)
            for d in ds:
                if d["decision"] == "DECIDED":
                    continue
                weak = d["make_conflict"] and d["colour_conflict"]
                if d["key"] not in strong and not weak:
                    continue
                r = d["row"]
                d["want_status"] = CLONE
                d["mark"] = plate
                d["codes"] = [c for c in d["codes"] if c not in ("A5", "A1")] + ["A3"]
                d["decision"] = AUTO if d["key"] in strong else REVIEW
                d["probability"] = None
                d["clone"] = {
                    "registered": {"make": reg_mm[0], "model": reg_mm[1], "colour": reg_colour},
                    "seen": {"make": r.get("make"), "model": r.get("model"), "colour": r.get("colour")},
                    "impossible_journeys": [strong[d["key"]]] if strong.get(d["key"]) else
                    [j for j in journeys if r.get("sighting_place") in (j["from"], j["to"])],
                    "other_sightings_of_the_second_vehicle": sum(
                        1 for x in conflicting if x is not d and (x["seen_mm"][0] == d["seen_mm"][0]
                                                                   or x["seen_colour"] == d["seen_colour"])),
                }
                if d["decision"] == REVIEW:
                    d["options"] = [{"id": "clone", "label": f"Another vehicle using {plate} (cloned plate)",
                                     "mark": plate, "status": CLONE},
                                    {"id": f"plate:{plate}", "label": f"It is {plate}; the camera misjudged the "
                                                                      f"vehicle", "mark": plate,
                                     "status": CONFIRMED},
                                    {"id": "keep", "label": "Keep as recorded", "mark": d["rec_raw"],
                                     "status": d["status"]}]

    def _read_issue(self, d, mark_col, status_col) -> Optional[Dict]:
        r, res, key = d["row"], d["res"], d["key"]
        evidence = {"frame": r.get("sighting_image"), "recorded": d["rec_raw"], "raw_ocr": r.get("raw_ocr_text"),
                    "seen": {"colour": r.get("colour"), "make": r.get("make"), "model": r.get("model"),
                             "type": r.get("vehicle_category")},
                    "place": r.get("sighting_place"), "time": str(r.get("sighting_time")),
                    "hypotheses": res["hypotheses"][:4],
                    "candidates": [{k: c[k] for k in ("plate", "probability", "channels", "vehicle", "evidence")}
                                   for c in res["candidates"][:3]],
                    "none_probability": res["none_probability"], "bands": res["bands"]}
        if d.get("clone"):
            evidence["clone"] = d["clone"]
        if d["decision"] == REVIEW and d.get("clone"):
            c = d["clone"]
            why = (f"Read {key} shows {d['mark']} on {_a(_vehicle_text(r.get('colour'), r.get('make')))}, "
                   f"but {d['mark']} is registered to {_a(_vehicle_text(c['registered']['colour'], c['registered']['make']))}: "
                   f"a cloned plate, or the camera misjudged the vehicle.")
            return self._issue("A3", "camera", key, "read", [], REVIEW, None, why, evidence,
                               options=d["options"], fingerprint=d["e"]["fp"], codes=d["codes"])
        if d["decision"] == REVIEW:
            top = res["candidates"][0] if res["candidates"] else None
            n_close = sum(1 for c in res["candidates"] if c["probability"] >= 0.05)
            why = (f"Read {key} recorded '{d['rec_raw']}'. " +
                   (f"The best match, {top['plate']}, has probability {_pr(top['probability'], res['bands']['auto'])} "
                    f"({_n(n_close, 'plausible vehicle')}), below the {res['bands']['auto']:.2f} needed to change "
                    f"the record automatically." if top else "No registered vehicle is close."))
            return self._issue(d["codes"][0], "camera", key, "read", [], REVIEW, d["probability"], why, evidence,
                               options=d["options"], fingerprint=d["e"]["fp"], codes=d["codes"])
        changes = []
        if mark_col and d["mark"] != d["rec_raw"]:
            changes.append({"attribute": "vehicle_mark", "column": mark_col, "old": d["rec_raw"], "new": d["mark"]})
        if status_col and d["want_status"] != (r.get("quality_status") or AS_RECORDED):
            changes.append({"attribute": "quality_status", "column": status_col,
                            "old": r.get("quality_status"), "new": d["want_status"]})
        elif status_col and r.get("quality_status") is None and changes:
            changes.append({"attribute": "quality_status", "column": status_col, "old": None,
                            "new": d["want_status"]})
        if not changes:
            return None
        codes = d["codes"] or ["A5"]
        code = "A3" if "A3" in codes else ("A9" if "A9" in codes else codes[0])
        seen = _vehicle_text(r.get("colour"), " ".join(x for x in (r.get("make"), r.get("model")) if x and x != "UNKNOWN"))
        if code == "A3":
            c = d["clone"]
            reg = c["registered"]
            j = c["impossible_journeys"]
            others = c['other_sightings_of_the_second_vehicle']
            why = (f"Read {key} shows {d['mark']} on {_a(seen)}, but {d['mark']} is registered to "
                   f"{_a(_vehicle_text(reg.get('colour'), _vehicle_text(reg.get('make'), reg.get('model'))))}. " +
                   (f"The plate was also seen {j[0]['km']} km away, an implied {j[0]['implied_kmh']} km/h. "
                    if j else (f"{_n(others, 'other sighting')} {'shows' if others == 1 else 'show'} the same "
                               f"second vehicle. " if others else "")) +
                   "Flagged as a suspected cloned plate and excluded from the vehicle's sightings.")
        elif d["want_status"] == UNREGISTERED:
            why = (f"Read {key} reads {d['mark']}, a valid plate that no register holds "
                   f"(P(none) = {res['none_probability']:.2f}): an unregistered vehicle on the road.")
        elif d["want_status"] == JUNK:
            why = (f"Read {key} recorded '{d['rec_raw']}', which matches no plate (P(none) = "
                   f"{res['none_probability']:.2f}). Quarantined so it is not counted as a vehicle.")
        elif code == "A5":
            why = f"Read {key} recorded '{d['rec_raw']}' with stray spaces or case; the plate is {d['mark']}."
        elif d["decision"] == "DECIDED":
            why = f"Read {key}: {d['why']}."
        else:
            best = res["candidates"][0] if res["candidates"] else {}
            ops = "; ".join((best.get("evidence") or {}).get("plate", {}).get("ops", [])[:3])
            prefix = ("The register changed since this read was corrected. " if code == "A9" else "")
            why = (f"{prefix}Read {key} recorded '{d['rec_raw']}'. The image's OCR passes and the camera's view "
                   f"({seen}) point to {d['mark']} with probability {d['probability']:.2f}" +
                   (f" ({ops})." if ops else "."))
        severity = d["severity"]
        return self._issue(code, "camera", key, "read", changes, AUTO if d["decision"] in (AUTO, "DECIDED") else REVIEW,
                           d["probability"], why, evidence, fingerprint=d["e"]["fp"], codes=codes, severity=severity)

    # ------------------------------------------------------------------
    # RTO register (A3 repaint, A5 format, A7 duplicates)
    # ------------------------------------------------------------------
    def colour_posterior(self, plate: str, seen_rows: Optional[List[Dict]] = None) -> Dict:
        """P(true colour | camera sightings, police record), starting from trust in the register."""
        v = self.svc.registry.get(plate) or {}
        reg = v.get("colour")
        rows = self.attribution.get(plate, []) if seen_rows is None else seen_rows
        seen = [context.colour_family(r.get("colour")) for r in rows]
        seen = [s for s in seen if s]
        police = [context.colour_family(r.get("colour")) for r in self.tables.get("police", [])
                  if plate_text.normalise(r.get("vehicle_mark")) == plate]
        police = [c for c in police if c]
        fams = list(catalog.COLOURS)
        if not reg or reg not in fams:
            return {"registered": reg, "seen": seen, "police": police, "best": reg, "posterior": None}
        logp = {}
        for c in fams:
            prior = (1 - REPAINT_PRIOR) if c == reg else REPAINT_PRIOR / (len(fams) - 1)
            ll = math.log(prior)
            for s in seen:
                ll += math.log(max(self.svc.colour.p.get(c, {}).get(s, 1e-4), 1e-6))
            for s in police:
                ll += math.log(RECORD_COLOUR_RELIABILITY if s == c
                               else (1 - RECORD_COLOUR_RELIABILITY) / (len(fams) - 1))
            logp[c] = ll
        m = max(logp.values())
        z = sum(math.exp(x - m) for x in logp.values())
        post = {c: math.exp(x - m) / z for c, x in logp.items()}
        best = max(post, key=post.get)
        return {"registered": reg, "seen": seen, "police": police, "best": best,
                "posterior": round(post[best], 4), "p_registered": round(post[reg], 4)}

    def _rto(self, decisions) -> List[Dict]:
        rows = self.tables["rto"]
        mark_col = self.gw.column("rto", "vehicle_mark")
        colour_col = self.gw.column("rto", "colour")
        style = house_style(r.get("vehicle_mark") for r in rows)
        issues = []
        by_canon = defaultdict(list)
        for r in rows:
            by_canon[plate_text.normalise(r.get("vehicle_mark"))].append(r)
        doomed = set()
        for plate, rs in by_canon.items():
            if not plate or len(rs) < 2:
                continue
            keep = min(rs, key=lambda r: (r.get("vehicle_mark") != styled(plate, style), str(r["_key"])))
            for r in rs:
                if r is keep:
                    continue
                same = {k: v for k, v in r.items() if not k.startswith("_") and k != "vehicle_mark"} == \
                       {k: v for k, v in keep.items() if not k.startswith("_") and k != "vehicle_mark"}
                doomed.add(r["_key"])
                issues.append(self._issue(
                    "A7", "rto", r["_key"], "duplicate", [], AUTO if same else REVIEW, 1.0 if same else None,
                    f"The register holds {plate} twice ('{r.get('vehicle_mark')}' and '{keep.get('vehicle_mark')}')."
                    + (" The rows are otherwise identical, so the copy is removed." if same else
                       " Their particulars differ, so a person must choose."),
                    {"kept": keep.get("vehicle_mark"), "duplicate": r.get("vehicle_mark"), "row": r["_row"]},
                    op="delete", fingerprint=_row_fp(r),
                    options=None if same else [{"id": "delete", "label": f"Remove '{r.get('vehicle_mark')}'",
                                                "op": "delete"},
                                               {"id": "keep", "label": "Keep both"}]))
        for r in rows:
            if r["_key"] in doomed:
                continue
            raw = r.get("vehicle_mark")
            plate = plate_text.normalise(raw)
            if plate and not plate_text.is_valid(plate):
                issues.append(self._issue(
                    "A5", "rto", r["_key"], "grammar", [], REVIEW, None,
                    f"The register entry '{raw}' does not follow the national plate grammar.",
                    {"raw": raw}, fingerprint=_row_fp(r),
                    options=[{"id": "keep", "label": "Keep the entry as it is"},
                             {"id": "delete", "label": "Remove the entry", "op": "delete"}]))
            elif plate and mark_col and raw != styled(plate, style):
                want = styled(plate, style)
                issues.append(self._issue(
                    "A5", "rto", r["_key"], "format",
                    [{"attribute": "vehicle_mark", "column": mark_col, "old": raw, "new": want}], AUTO, 1.0,
                    f"The register writes plates as '{styled('DL3CAB1234', style)}'; '{raw}' becomes '{want}'.",
                    {"house_style": style}, fingerprint=_row_fp(r)))
            if plate in self.svc.registry and colour_col:
                cp = self.colour_posterior(plate)
                self.believed_colour[plate] = (cp["best"], cp["posterior"] or 1.0)
                if cp["best"] and cp["best"] != cp["registered"] and (cp["posterior"] or 0) >= REPAINT_REVIEW:
                    auto = cp["posterior"] >= REPAINT_AUTO
                    old = r.get("colour")
                    issues.append(self._issue(
                        "A3", "rto", r["_key"], "colour",
                        [{"attribute": "colour", "column": colour_col, "old": old, "new": cp["best"]}],
                        AUTO if auto else REVIEW, cp["posterior"],
                        f"{plate} is registered as {old}, but {len(cp['seen'])} camera sightings saw it "
                        f"{', '.join(cp['seen'])}" + (f", and the police record says {', '.join(cp['police'])}"
                                                       if cp.get('police') else "") +
                        f". Allowing for the camera's colour errors, P(it is {cp['best']}) = "
                        f"{cp['posterior']:.2f}: the register's colour is out of date (a repaint) or was "
                        f"entered wrongly.",
                        {"posterior": cp, "sightings": [{"read": x["_key"], "colour": x.get("colour"),
                                                         "frame": x.get("sighting_image")}
                                                        for x in self.attribution.get(plate, [])]},
                        fingerprint=_fp(_row_fp(r), cp["seen"]),
                        options=None if auto else [
                            {"id": "apply", "label": f"Record the colour as {cp['best']}",
                             "changes": [{"attribute": "colour", "column": colour_col, "old": old, "new": cp["best"]}]},
                            {"id": "keep", "label": f"Keep {old}"}]))
        return issues

    # ------------------------------------------------------------------
    # Agency records (A4, A5, A6, A7, A8)
    # ------------------------------------------------------------------
    def _plate_issue(self, source, r, style, key_is_plate=False, taken=frozenset()) -> Tuple[Optional[Dict], Optional[str]]:
        """Typo and format checks for an agency record's plate. Returns (issue, linked registered plate)."""
        mark_col = self.gw.column(source, "vehicle_mark")
        raw = r.get("vehicle_mark")
        plate = plate_text.normalise(raw)
        if not plate:
            return None, None
        if plate in self.svc.registry:
            want = styled(plate, style)
            if raw != want and (not key_is_plate or want not in taken):
                return self._issue("A5", source, r["_key"], "plate",
                                   [{"attribute": "vehicle_mark", "column": mark_col, "old": raw, "new": want}],
                                   AUTO, 1.0, f"This agency writes plates as '{styled('MH12AB1234', style)}'; "
                                              f"'{raw}' becomes '{want}'.",
                                   {"house_style": style, "pattern": plate_text.pattern_class(raw)},
                                   fingerprint=_row_fp(r)), plate
            return None, plate
        rec = AgencyRecord(plate=raw, owner=r.get("owner"), chassis=r.get("chassis"),
                           description=r.get("vehicle_description"), colour=r.get("colour"))
        res = self.svc.resolve_record(rec)
        ev = {"candidates": res["candidates"][:3], "none_probability": res["none_probability"],
              "record": {"owner": r.get("owner"), "chassis": r.get("chassis"),
                         "description": r.get("vehicle_description"), "colour": r.get("colour")}}
        if res["decision"] == BAND_AUTO:
            target = res["best"]
            want = styled(target, style)
            if key_is_plate and want in taken:
                return self._issue("A7", source, r["_key"], "plate", [], REVIEW, res["best_probability"],
                                   f"'{raw}' should read {target}, but this register already holds a row for "
                                   f"{target}: the two rows need merging by a person.", ev,
                                   fingerprint=_row_fp(r),
                                   options=[{"id": "keep", "label": "Leave both rows"}]), None
            c = res["candidates"][0]["evidence"]
            reasons = [f"plate {', '.join(c.get('plate_ops', [])[:2]) or 'close'}"]
            if c.get("chassis") == "matches":
                reasons.append("chassis matches")
            if r.get("owner"):
                reasons.append(f"owner name similarity {c.get('name_similarity', 0):.2f}")
            reasons.append(f"model: {(c.get('model') or {}).get('verdict', 'n/a')}")
            return self._issue("A4", source, r["_key"], "plate",
                               [{"attribute": "vehicle_mark", "column": mark_col, "old": raw, "new": want}],
                               AUTO, res["best_probability"],
                               f"'{raw}' matches no registered vehicle. {target} does, with probability "
                               f"{res['best_probability']:.2f} ({'; '.join(reasons)}).", ev,
                               fingerprint=_row_fp(r), codes=["A4", "A5"] if raw != styled(plate, style) else ["A4"]), target
        if res["decision"] == BAND_REVIEW:
            opts = [{"id": f"plate:{c['plate']}", "label": f"It is {c['plate']}", "probability": c["probability"],
                     "changes": [{"attribute": "vehicle_mark", "column": mark_col, "old": raw,
                                  "new": styled(c["plate"], style)}]}
                    for c in res["candidates"][:3] if not (key_is_plate and styled(c["plate"], style) in taken)]
            opts.append({"id": "keep", "label": "Keep: a vehicle the RTO has not registered"})
            return self._issue("A4", source, r["_key"], "plate", [], REVIEW, res["best_probability"],
                               f"'{raw}' matches no registered vehicle. The closest, "
                               f"{res['candidates'][0]['plate'] if res['candidates'] else 'none'}, has probability "
                               f"{res['best_probability']:.2f}: not enough to change an agency's record unseen.",
                               ev, options=opts, fingerprint=_row_fp(r)), None
        # ABSTAIN: a record of a vehicle the RTO never registered -- a finding, not an error
        want = styled(plate, style)
        if plate_text.is_valid(plate) and raw != want and (not key_is_plate or want not in taken):
            return self._issue("A5", source, r["_key"], "plate",
                               [{"attribute": "vehicle_mark", "column": mark_col, "old": raw, "new": want}],
                               AUTO, 1.0, f"'{raw}' becomes '{want}' (house style). The plate itself belongs to "
                                          f"no registered vehicle (P(none) = {res['none_probability']:.2f}).",
                               ev, fingerprint=_row_fp(r)), None
        return self._issue("A4", source, r["_key"], "unregistered", [], FINDING, res["none_probability"],
                           f"{source.capitalize()} holds a record for {plate}, which the RTO has not registered "
                           f"and which is not a mistyped registered plate (P(none) = {res['none_probability']:.2f}).",
                           ev, severity="finding", fingerprint=_row_fp(r)), None

    def _description_issue(self, source, r, plate, style_fn) -> Optional[Dict]:
        col = self.gw.column(source, "vehicle_description")
        desc = r.get("vehicle_description")
        v = self.svc.registry.get(plate) or {}
        reg_mm = (v.get("make_canonical"), v.get("model_canonical"))
        if not col or not desc or not reg_mm[1]:
            return None
        rec_mm = context.parse_vehicle(desc)
        agree = context.model_agreement(rec_mm, reg_mm)
        if agree is None or agree >= 0.5:
            return None
        support_reg = support_rec = 0
        for s in self.attribution.get(plate, []):
            seen = context.parse_vehicle(s.get("model"), make_hint=s.get("make"))
            a_reg, a_rec = context.model_agreement(seen, reg_mm), context.model_agreement(seen, rec_mm)
            if a_reg is not None and a_reg >= 0.5:
                support_reg += 1
            elif a_rec is not None and a_rec >= 0.5:
                support_rec += 1
        want = style_fn(*reg_mm)
        ev = {"recorded": desc, "parsed": rec_mm, "register": reg_mm, "camera_support_register": support_reg,
              "camera_support_record": support_rec}
        if support_rec > support_reg:
            return self._issue("A8", source, r["_key"], "description", [], REVIEW, None,
                               f"'{desc}' names {_a(_vehicle_text(*rec_mm))}, the register {_a(_vehicle_text(*reg_mm))}, "
                               f"and {support_rec} camera sightings side with '{desc}'. The register may be wrong.",
                               ev, fingerprint=_row_fp(r),
                               options=[{"id": "apply", "label": f"Use the register's {want}",
                                         "changes": [{"attribute": "vehicle_description", "column": col,
                                                      "old": desc, "new": want}]},
                                        {"id": "keep", "label": f"Keep '{desc}'"}])
        cams = f" and {support_reg} camera sightings confirm it" if support_reg else ""
        return self._issue("A8", source, r["_key"], "description",
                           [{"attribute": "vehicle_description", "column": col, "old": desc, "new": want}],
                           AUTO, None, f"'{desc}' names {_a(_vehicle_text(*rec_mm))}, but {plate} is registered as "
                                       f"{_vehicle_text(*reg_mm)}{cams}.", ev, fingerprint=_row_fp(r))

    def _insurance(self, decisions) -> List[Dict]:
        rows = self.tables["insurance"]
        style = house_style(r.get("vehicle_mark") for r in rows)
        today = date.today()
        cols = {a: self.gw.column("insurance", a) for a in
                ("cover_begins", "cover_ends", "declared_policy_state", "owner", "chassis")}
        issues = []

        # A7: identical policies under two references
        groups = defaultdict(list)
        for r in rows:
            sig = _fp(plate_text.normalise(r.get("vehicle_mark")),
                      {k: v for k, v in r.items() if not k.startswith("_") and k not in ("policy_id", "vehicle_mark")})
            groups[sig].append(r)
        doomed = set()
        for rs in groups.values():
            if len(rs) < 2:
                continue
            rs = sorted(rs, key=lambda r: str(r["_key"]))
            for r in rs[1:]:
                doomed.add(r["_key"])
                issues.append(self._issue(
                    "A7", "insurance", r["_key"], "duplicate", [], AUTO, 1.0,
                    f"Policy {r['_key']} repeats policy {rs[0]['_key']} field for field (same vehicle, insurer, "
                    f"cover dates and holder): a double entry. The later reference is removed.",
                    {"kept": rs[0]["_key"], "row": r["_row"]}, op="delete", fingerprint=_row_fp(r)))

        for r in rows:
            if r["_key"] in doomed:
                continue
            issue, plate = self._plate_issue("insurance", r, style)
            if issue:
                issues.append(issue)
            # A6: dates and the label that describes them
            b, e = _as_date(r.get("cover_begins")), _as_date(r.get("cover_ends"))
            if b and e and b > e and cols["cover_begins"] and cols["cover_ends"]:
                issues.append(self._issue(
                    "A6", "insurance", r["_key"], "dates",
                    [{"attribute": "cover_begins", "column": cols["cover_begins"], "old": r.get("cover_begins"),
                      "new": r.get("cover_ends")},
                     {"attribute": "cover_ends", "column": cols["cover_ends"], "old": r.get("cover_ends"),
                      "new": r.get("cover_begins")}],
                    AUTO, 1.0, f"Cover begins {b} after it ends {e}: the dates were entered the wrong way round.",
                    {"begins": str(b), "ends": str(e)}, fingerprint=_row_fp(r)))
                b, e = e, b
            label = r.get("declared_policy_state")
            if e and label and cols["declared_policy_state"]:
                if str(label).strip().lower() == "active" and e < today:
                    issues.append(self._issue(
                        "A6", "insurance", r["_key"], "label",
                        [{"attribute": "declared_policy_state", "column": cols["declared_policy_state"],
                          "old": label, "new": "Expired"}],
                        AUTO, 1.0, f"Labelled {label}, but the cover ended on {e} (rule date_over_label: the dates "
                                   f"govern).", {"ends": str(e), "today": str(today)}, fingerprint=_row_fp(r)))
                elif str(label).strip().lower() in ("expired", "lapsed") and b and b <= today <= e:
                    issues.append(self._issue(
                        "A6", "insurance", r["_key"], "label", [], REVIEW, None,
                        f"Labelled {label}, yet the cover runs from {b} to {e}. It may have been cancelled early.",
                        {"begins": str(b), "ends": str(e)}, fingerprint=_row_fp(r),
                        options=[{"id": "apply", "label": "Mark it Active",
                                  "changes": [{"attribute": "declared_policy_state",
                                               "column": cols["declared_policy_state"], "old": label,
                                               "new": "Active"}]},
                                 {"id": "keep", "label": f"Keep {label}"}]))
            if not plate:
                continue
            v = self.svc.registry[plate]
            # A8: owner
            owner, keeper = r.get("owner"), v.get("owner")
            if owner and keeper and owner != keeper and cols["owner"]:
                sim, why = context.name_similarity(owner, keeper)
                change = [{"attribute": "owner", "column": cols["owner"], "old": owner, "new": keeper}]
                if sim >= AUTO_NAME:
                    issues.append(self._issue(
                        "A8", "insurance", r["_key"], "owner", change, AUTO, sim,
                        f"Policyholder '{owner}' is the registered keeper '{keeper}' written another way ({why}).",
                        {"similarity": sim, "why": why}, fingerprint=_row_fp(r)))
                else:
                    issues.append(self._issue(
                        "A8", "insurance", r["_key"], "owner", [], REVIEW, sim,
                        f"Policyholder '{owner}' and registered keeper '{keeper}' "
                        f"{'may be the same person' if sim >= REVIEW_NAME else 'look like different people'} "
                        f"({why}).", {"similarity": sim, "why": why}, fingerprint=_row_fp(r),
                        options=[{"id": "apply", "label": f"Use the register's name '{keeper}'", "changes": change},
                                 {"id": "keep", "label": f"Keep '{owner}' (a different holder)"}]))
            # A8: description
            di = self._description_issue("insurance", r, plate, lambda mk, mo: _vehicle_text(mk, mo))
            if di:
                issues.append(di)
            # A8: chassis
            chassis, reg_chassis = r.get("chassis"), v.get("chassis")
            if cols["chassis"] and reg_chassis:
                if not chassis:
                    issues.append(self._issue(
                        "A8", "insurance", r["_key"], "chassis",
                        [{"attribute": "chassis", "column": cols["chassis"], "old": chassis, "new": reg_chassis}],
                        AUTO, 1.0, f"The policy has no chassis number; {plate}'s is {reg_chassis} in the register.",
                        {"register": reg_chassis}, fingerprint=_row_fp(r)))
                elif chassis != reg_chassis:
                    issues.append(self._issue(
                        "A8", "insurance", r["_key"], "chassis", [], REVIEW, None,
                        f"The policy's chassis {chassis} differs from {plate}'s {reg_chassis} in the register: "
                        f"a different vehicle, or a typing error.", {"register": reg_chassis, "policy": chassis},
                        fingerprint=_row_fp(r),
                        options=[{"id": "apply", "label": f"Use the register's {reg_chassis}",
                                  "changes": [{"attribute": "chassis", "column": cols["chassis"], "old": chassis,
                                               "new": reg_chassis}]},
                                 {"id": "keep", "label": "Keep the policy's chassis"}]))
        return issues

    def _police(self, decisions) -> List[Dict]:
        rows = self.tables["police"]
        style = house_style(r.get("vehicle_mark") for r in rows)
        colour_col = self.gw.column("police", "colour")
        key_is_plate = self.gw.primary_key("police") == self.gw.column("police", "vehicle_mark")
        taken = frozenset(r.get("vehicle_mark") for r in rows)
        issues = []
        for r in rows:
            issue, plate = self._plate_issue("police", r, style, key_is_plate=key_is_plate, taken=taken)
            if issue:
                issues.append(issue)
            if not plate:
                continue
            di = self._description_issue("police", r, plate,
                                         lambda mk, mo: f"{mo} ({(mk or '').split()[0].lower()})" if mk else mo)
            if di:
                issues.append(di)
            seen = context.colour_family(r.get("colour"))
            believed, post = self.believed_colour.get(plate, (self.svc.registry[plate].get("colour"), 1.0))
            if colour_col and seen and believed and seen != believed:
                change = [{"attribute": "colour", "column": colour_col, "old": r.get("colour"),
                           "new": believed.lower()}]
                auto = post >= REPAINT_AUTO
                issues.append(self._issue(
                    "A8", "police", r["_key"], "colour", change if auto else [], AUTO if auto else REVIEW, post,
                    f"The police record says {r.get('colour')}; the register and the cameras say {believed.lower()} "
                    f"(P = {post:.2f}).", {"believed": believed, "posterior": post}, fingerprint=_row_fp(r),
                    options=None if auto else [{"id": "apply", "label": f"Record {believed.lower()}",
                                                "changes": change},
                                               {"id": "keep", "label": f"Keep {r.get('colour')}"}]))
        return issues

    # ------------------------------------------------------------------
    def _issue(self, code, source, key, group, changes, decision, probability, explanation, evidence,
               options=None, op="update", severity="anomaly", fingerprint=None, codes=None) -> Dict:
        issue = {"id": _iid(source, key, group), "code": code, "codes": codes or [code], "title": CODES[code],
                 "source": source, "table": self.gw.table(source), "key": key, "group": group, "op": op,
                 "changes": changes, "decision": decision,
                 "probability": None if probability is None else round(float(probability), 4),
                 "explanation": explanation, "evidence": evidence, "options": options or [],
                 "severity": severity, "fingerprint": fingerprint}
        issue["recommended"] = _recommend(issue) if decision == REVIEW else None
        return issue

    # ------------------------------------------------------------------
    # Applying, reviewing, undoing
    # ------------------------------------------------------------------
    def _find(self, issue_id: str) -> Optional[Dict]:
        for i in (self.last or {}).get("issues", []) + (self.last or {}).get("acknowledged", []):
            if i["id"] == issue_id:
                return i
        return None

    def _write(self, issue: Dict, op: str, changes: List[Dict], decided_by: str) -> Dict:
        source, key = issue["source"], issue["key"]
        try:
            if op == "delete":
                n = self.gw.delete_row(source, key)
                row = (issue.get("evidence") or {}).get("row")
                if n == 1:
                    cid = self.audit.record(issue, "delete", [], row, decided_by)
                    return {"ok": True, "change_id": cid, "issue": issue["id"]}
            else:
                if not changes:
                    return {"ok": True, "change_id": None, "issue": issue["id"], "note": "nothing to write"}
                n = self.gw.update_values(source, key, changes)
                if n == 1:
                    cid = self.audit.record(issue, "update", changes, None, decided_by)
                    return {"ok": True, "change_id": cid, "issue": issue["id"]}
            return {"ok": False, "issue": issue["id"],
                    "error": "the record changed since the scan (or no longer exists); re-scan and try again"}
        except SourceUnavailable as exc:
            return {"ok": False, "issue": issue["id"], "error": str(exc)}
        except Exception as exc:                                    # noqa: BLE001
            return {"ok": False, "issue": issue["id"], "error": f"{type(exc).__name__}: {exc}"}

    def apply(self, issue_ids: Optional[List[str]] = None, rounds: int = 3) -> Dict:
        """
        Apply the named AUTO issues, or every AUTO issue when none are named.

        Applying all of them repeats until nothing new appears. A fix can reveal
        the next one: a policy's corrected plate links it to a registered
        vehicle, and only then can its holder's name be compared with the keeper's.
        """
        with self._lock:
            if self.last is None:
                self.scan()

            def order(i):
                pk = self.gw.primary_key(i["source"])
                changes_key = any(c["column"] == pk for c in i["changes"])
                return (0 if i["op"] == "delete" else (2 if changes_key else 1))

            results, attempted = [], set()
            for _ in range(1 if issue_ids else rounds):
                pool = self.last["issues"]
                if issue_ids:
                    wanted = set(issue_ids)
                    named = [i for i in pool if i["id"] in wanted]
                    for i in named:
                        if i["decision"] != AUTO:
                            results.append({"ok": False, "issue": i["id"],
                                            "error": "this one needs a person's decision: choose one of its options"})
                    missing = wanted - {i["id"] for i in named}
                    results += [{"ok": False, "issue": m, "error": "no longer open (re-scan)"} for m in missing]
                    todo = [i for i in named if i["decision"] == AUTO and (i["changes"] or i["op"] == "delete")]
                else:
                    todo = [i for i in pool if i["decision"] == AUTO and (i["changes"] or i["op"] == "delete")
                            and i["id"] not in attempted]
                if not todo:
                    break
                for i in sorted(todo, key=order):
                    attempted.add(i["id"])
                    results.append(self._write(i, i["op"], i["changes"], "auto"))
                self.scan()
            return {"applied": sum(1 for r in results if r["ok"]),
                    "failed": [r for r in results if not r["ok"]],
                    "summary_after": self.last["summary"]}

    def review(self, issue_id: str, option_id: str, note: str = "") -> Dict:
        with self._lock:
            issue = self._find(issue_id)
            if issue is None:
                self.scan()
                issue = self._find(issue_id)
            if issue is None:
                return {"ok": False, "error": "no such open issue (re-scan)"}
            opt = next((o for o in issue["options"] if o["id"] == option_id), None)
            if opt is None and option_id != "keep":
                return {"ok": False, "error": f"option {option_id} not offered for this issue"}
            opt = opt or {"id": "keep", "label": "Keep as recorded"}
            result = {"ok": True}
            if issue["source"] == "camera" and issue["group"] == "read":
                # remember the choice for as long as the image evidence is unchanged
                r = next(x for x in self.tables["camera"] if x["_key"] == issue["key"])
                changes = []
                mark_col = self.gw.column("camera", "vehicle_mark")
                status_col = self.gw.column("camera", "quality_status")
                if opt.get("mark") is not None and opt["mark"] != r.get("vehicle_mark"):
                    changes.append({"attribute": "vehicle_mark", "column": mark_col, "old": r.get("vehicle_mark"),
                                    "new": opt["mark"]})
                if status_col and opt.get("status") and opt["status"] != r.get("quality_status"):
                    changes.append({"attribute": "quality_status", "column": status_col,
                                    "old": r.get("quality_status"), "new": opt["status"]})
                if changes:
                    result = self._write(issue, "update", changes, "review")
                if result["ok"]:
                    self.audit.decide(issue_id, {k: opt.get(k) for k in ("id", "label", "mark", "status")},
                                      issue["fingerprint"], note)
            elif opt["id"] == "keep":
                self.audit.decide(issue_id, {"id": "keep", "label": opt.get("label")}, issue["fingerprint"], note)
            else:
                op = opt.get("op", "update")
                result = self._write(issue, op, opt.get("changes") or [], "review")
            after = self.scan()
            return dict(result, summary_after=after["summary"])

    def undo(self, change_id: int) -> Dict:
        with self._lock:
            ch = self.audit.get(change_id)
            if not ch:
                return {"ok": False, "error": "no such change"}
            if ch.get("undone_at"):
                return {"ok": False, "error": "already undone"}
            source, key = ch["source"], ch["key"]
            try:
                if ch["op"] == "delete":
                    n = self.gw.insert_row(source, ch["row"])
                else:
                    pk = self.gw.primary_key(source)
                    for c in ch["changes"]:
                        if c["column"] == pk:
                            key = c["new"]              # the row is now filed under its new key
                    n = self.gw.update_values(source, key, [{"column": c["column"], "old": c["new"], "new": c["old"]}
                                                            for c in ch["changes"]])
            except SourceUnavailable as exc:
                return {"ok": False, "error": str(exc)}
            if n != 1:
                return {"ok": False, "error": "the record has changed since this fix, so it was not reverted"}
            self.audit.mark_undone(change_id)
            self.audit.forget(ch["issue_id"])
            after = self.scan()
            return {"ok": True, "summary_after": after["summary"]}

    # ------------------------------------------------------------------
    # Questions the UI asks
    # ------------------------------------------------------------------
    def reads_for_vehicle(self, plate: str, min_p: float = 0.02) -> List[Dict]:
        """Every camera read that may show this vehicle, exact or approximate (rubric 1, vice versa)."""
        plate = plate_text.normalise(plate)
        out = []
        with self._lock:
            if "camera" not in self.tables:
                self.refresh(("camera", "rto"))
            for r in self.tables.get("camera", []):
                e = self.resolution(r)
                res = e["res"]
                hit = next((c for c in res["candidates"] if c["plate"] == plate), None)
                exact = plate_text.normalise(r.get("vehicle_mark")) == plate
                if not hit and not exact:
                    continue
                p = hit["probability"] if hit else 0.0
                if p < min_p and not exact:
                    continue
                out.append({"read_id": r["_key"], "recorded": r.get("vehicle_mark"), "raw_ocr": r.get("raw_ocr_text"),
                            "status": r.get("quality_status"), "frame": r.get("sighting_image"),
                            "place": r.get("sighting_place"), "time": str(r.get("sighting_time")),
                            "seen": {"colour": r.get("colour"), "make": r.get("make"), "model": r.get("model")},
                            "probability": p, "exact": exact, "decision": res["decision"],
                            "best": res["candidates"][0]["plate"] if res["candidates"] else None,
                            "evidence": hit["evidence"] if hit else None})
        out.sort(key=lambda x: (-x["probability"], x["read_id"]))
        return out

    def records_for_vehicle(self, plate: str) -> List[Dict]:
        """Agency records that name this vehicle, exactly or through a typo."""
        plate = plate_text.normalise(plate)
        out = []
        with self._lock:
            for source in ("insurance", "police"):
                for r in self.tables.get(source, []):
                    raw = r.get("vehicle_mark")
                    canon = plate_text.normalise(raw)
                    if canon == plate:
                        out.append({"source": source, "key": r["_key"], "recorded": raw, "probability": 1.0,
                                    "how": "exact (after canonicalisation)"})
                    elif canon and canon not in self.svc.registry and \
                            context.travel_feasible is not None and abs(len(canon) - len(plate)) <= 2:
                        res = self.svc.resolve_record(AgencyRecord(plate=raw, owner=r.get("owner"),
                                                                   chassis=r.get("chassis"),
                                                                   description=r.get("vehicle_description"),
                                                                   colour=r.get("colour")))
                        hit = next((c for c in res["candidates"] if c["plate"] == plate), None)
                        if hit and hit["probability"] >= 0.02:
                            out.append({"source": source, "key": r["_key"], "recorded": raw,
                                        "probability": hit["probability"], "how": res["decision"],
                                        "evidence": hit["evidence"]})
        out.sort(key=lambda x: -x["probability"])
        return out
