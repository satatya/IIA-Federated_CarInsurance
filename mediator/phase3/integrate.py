"""
Turn the accumulated context into an answer: entities, a timeline, findings.

The rows came from six databases in six vocabularies. Here they become
vehicles and people (entity.py), one timeline of dated events with the agency
each event came from, the relationships between them, and findings: the
cross-agency facts no single database could state -- a vehicle seen on camera
after it was reported stolen, a theft claim settled for a vehicle the cameras
still see, an RTO record never told about a scrapping, a claim citing an FIR
the police tie to a different vehicle.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from matching import plate_text

from . import entity, rdr


def plate_of(raw) -> Optional[str]:
    """A canonical plate, or None for 'UNKNOWN', 'NOT KNOWN' and other words in a plate column."""
    p = plate_text.normalise(raw or "")
    if not p or not any(c.isdigit() for c in p) or sum(c.isalpha() for c in p) < 2:
        return None
    return p


PARTIAL_RE = re.compile(r"(?<![A-Z0-9])([A-Z]{2})[\s\-]?(\d{1,2})[\s\-]?([A-Z][A-Z\*]{0,2})[\s\-]?([\d\*]{4})(?![A-Z0-9\*])")


ENDING_RE = re.compile(r"(?<![A-Z0-9])([A-Z]{2})\s?(\d{1,2})\s?([A-Z]{1,3})\s+ENDING\s+(\d{2})(?!\d)")


def partial_patterns(text: str) -> List[Dict]:
    """Partial plates a witness or a reporter wrote ('HR 12 E* 21**', 'DL 35 AX **39')."""
    out = []
    for m in PARTIAL_RE.finditer((text or "").upper()):
        st, dist, series, num = m.groups()
        if "*" not in series + num:
            continue
        rx = (f"^{st}0?{int(dist)}" + "".join("[A-Z]" if c == "*" else c for c in series) +
              "".join(r"\d" if c == "*" else c for c in num) + "$")
        out.append({"text": m.group(0), "regex": re.compile(rx)})
    for m in ENDING_RE.finditer((text or "").upper()):
        st, dist, series, last = m.groups()
        out.append({"text": m.group(0), "regex": re.compile(f"^{st}0?{int(dist)}{series}\\d{{0,2}}{last}$")})
    return out


def _d(v) -> Optional[str]:
    if not v:
        return None
    return str(v)[:19]


def _day(v) -> Optional[date]:
    try:
        return date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None


def rupees(n) -> str:
    return f"₹{int(n or 0):,}"


class Context:
    """Indexes over the store, so the rules below read like the questions they answer."""

    def __init__(self, store: Dict):
        self.store = store
        self.rows = defaultdict(list)
        for item in store.values():
            self.rows[(item["node"], item["table"])].append(item)

    def get(self, node, table):
        return self.rows.get((node, table), [])

    def find(self, node, table, col, value):
        return [r for r in self.get(node, table) if str(r["data"].get(col)) == str(value)]


def plates_of(ctx: Context, item: Dict) -> List[str]:
    """The vehicle(s) a row is about, following parent rows inside the context."""
    n, t, d = item["node"], item["table"], item["data"]
    col = entity.VEHICLE_SOURCES.get((n, t))
    if col:
        p = plate_of(d.get(col))
        return [p] if p else []
    if n == "rto" and t in ("ownership", "registration_detail", "hypothecation"):
        p = plate_of(d.get("registration_mark"))
        return [p] if p else []
    if n == "insurance" and t in ("claim", "policy_holding", "premium_receipt"):
        return [p for r in ctx.find("insurance", "motor_policy", "policy_ref", d.get("policy_ref"))
                for p in [plate_of(r["data"].get("insured_vehicle_no"))] if p]
    if n == "police" and t in ("fir", "fir_party"):
        return [p for r in ctx.find("police", "fir_vehicle", "fir_no", d.get("fir_no"))
                for p in [plate_of(r["data"].get("vehicle_no"))] if p]
    if n == "camera" and t in ("read_capture", "read_alert"):
        return [p for r in ctx.find("camera", "anpr_read", "read_id", d.get("read_id"))
                for p in [plate_of(r["data"].get("observed_mark"))] if p]
    if n == "mot" and t in ("certificate", "inspection_defect"):
        return [p for r in ctx.find("mot", "inspection", "inspection_no", d.get("inspection_no"))
                for p in [plate_of(r["data"].get("subject_vehicle"))] if p]
    return []


# ======================================================================
# Timeline
# ======================================================================
def timeline(ctx: Context) -> List[Dict]:
    ev = []

    def add(item, when, kind, title, detail=None, severity=None):
        if not when:
            return
        ev.append({"when": _d(when), "kind": kind, "node": item["node"], "table": item["table"], "pk": item["pk"],
                   "plates": plates_of(ctx, item), "title": title, "detail": detail, "score": item["score"],
                   "severity": severity})

    owners = {r["data"].get("owner_id"): r["data"] for r in ctx.get("rto", "owner")}
    offices = {r["data"].get("office_code"): r["data"] for r in ctx.get("rto", "rto_office")}
    financers = {r["data"].get("financer_id"): r["data"] for r in ctx.get("rto", "financer")}
    for r in ctx.get("rto", "vehicle_register"):
        d = r["data"]
        det = next((x["data"] for x in ctx.find("rto", "registration_detail", "registration_mark",
                                                 d.get("registration_mark"))), {})
        off = offices.get(det.get("office_code"), {})
        add(r, d.get("first_reg_on"), "registration", f"Registered {d.get('maker') or ''} {d.get('model_name') or ''}".strip(),
            f"{d.get('body_colour') or ''}; {off.get('office_name') or det.get('office_code') or ''}; status {det.get('rc_status') or '?'}")
    for r in ctx.get("rto", "ownership"):
        d = r["data"]
        o = owners.get(d.get("owner_id"), {})
        add(r, d.get("owned_from"), "ownership",
            f"Owner #{d.get('owner_serial')}: {o.get('full_name') or d.get('owner_id')}",
            f"{d.get('transfer_reason')}" + (f"; until {d.get('owned_until')}" if d.get("owned_until") else "; current owner"))
    for r in ctx.get("rto", "hypothecation"):
        d = r["data"]
        f = financers.get(d.get("financer_id"), {})
        add(r, d.get("agreement_date"), "loan", f"Loan from {f.get('financer_name') or d.get('financer_id')}",
            f"{rupees(d.get('loan_amount'))}; " + (f"closed {d.get('closed_on')}" if d.get("closed_on") else "still open"))
    for r in ctx.get("insurance", "motor_policy"):
        d = r["data"]
        lo, hi = sorted([str(d.get("cover_from")), str(d.get("cover_upto"))])
        add(r, lo, "policy", f"Policy {d.get('policy_ref')} ({d.get('cover_kind')})",
            f"{d.get('underwriter')}; {lo} to {hi}; {d.get('policy_state')}"
            + ("; dates were entered inverted" if str(d.get("cover_from")) > str(d.get("cover_upto")) else ""))
    for r in ctx.get("insurance", "claim"):
        d = r["data"]
        sev = "warn" if str(d.get("claim_status", "")).startswith("Repudiated") else None
        add(r, d.get("loss_date"), "claim", f"Claim {d.get('claim_no')}: {d.get('loss_type')}",
            f"{d.get('loss_location')}; {d.get('claim_status')}"
            + (f", settled {rupees(d.get('settled_amount'))}" if d.get("settled_amount") else "")
            + (f"; police report {d.get('police_report_no')}" if d.get("police_report_no") else ""), sev)
    for r in ctx.get("police", "fir"):
        d = r["data"]
        sev = "alert" if "theft" in str(d.get("offence_head", "")).lower() else "warn"
        add(r, d.get("occurred_at"), "fir", f"{d.get('offence_head')} ({d.get('fir_no')})",
            f"{d.get('occurrence_place')}; {d.get('act_section')}; {d.get('case_status')}", sev)
    for r in ctx.get("police", "theft_and_scrap_register"):
        d = r["data"]
        if d.get("recovered_on"):
            add(r, d.get("recovered_on"), "recovery", "Recovered", f"case {d.get('case_ref')}")
        if d.get("shredded"):
            add(r, d.get("last_amended"), "scrap", "Scrapped", f"certificate {d.get('shred_cert')}", "warn")
    offences = {r["data"].get("offence_code"): r["data"] for r in ctx.get("police", "traffic_offence")}
    for r in ctx.get("police", "challan"):
        d = r["data"]
        o = offences.get(d.get("offence_code"), {})
        sev = "warn" if d.get("challan_status") in ("Pending", "Sent to virtual court") else None
        add(r, d.get("issued_at"), "challan", f"Challan {d.get('challan_no')}: {o.get('offence_desc') or d.get('offence_code')}",
            f"{d.get('place')}; {rupees(d.get('fine_inr'))}; {d.get('challan_status')}"
            + (f" on {d.get('paid_on')}" if d.get("paid_on") else "")
            + (f"; camera read {d.get('evidence_read_id')}" if d.get("evidence_read_id") else f"; by {d.get('issued_by')}"),
            sev)
    caps = {r["data"].get("read_id"): r["data"] for r in ctx.get("camera", "read_capture")}
    for r in ctx.get("camera", "anpr_read"):
        d = r["data"]
        c = caps.get(d.get("read_id"), {})
        add(r, d.get("observed_on"), "sighting", f"Seen at {d.get('gantry_location')}",
            f"read {d.get('read_id')} as {str(d.get('observed_mark') or '').strip()} (confidence {d.get('read_score')})"
            + (f"; {c.get('measured_speed_kmh')} km/h {c.get('direction', '')}" if c else "")
            + (f"; camera saw a {str(d.get('seen_colour') or '').lower()} {d.get('seen_model') or ''}".rstrip()))
    for r in ctx.get("camera", "read_alert"):
        d = r["data"]
        add(r, d.get("raised_at"), "alert", f"Camera alert: {d.get('alert_kind')}",
            f"{d.get('alert_detail')}" + (f"; forwarded as {d.get('forwarded_ref')}" if d.get("forwarded_ref") else ""),
            "alert" if "Hotlist" in str(d.get("alert_kind")) else "warn")
    certs = defaultdict(list)
    for r in ctx.get("mot", "certificate"):
        certs[r["data"].get("inspection_no")].append(r["data"])
    for r in ctx.get("mot", "inspection"):
        d = r["data"]
        cs = certs.get(d.get("inspection_no"), [])
        add(r, d.get("inspected_on"), "inspection", f"{d.get('inspection_kind')} test: {d.get('outcome')}",
            f"{d.get('odometer_km')} km" + (f"; certificate valid to {cs[0].get('valid_until')}" if cs else ""),
            "warn" if d.get("outcome") == "Fail" else None)
    for r in ctx.get("mot", "compliance_report"):
        d = r["data"]
        add(r, d.get("raised_on"), "finding", f"MoT finding: {d.get('finding')}", d.get("severity"), "warn")
    ev.sort(key=lambda e: e["when"] or "", reverse=True)
    return ev


# ======================================================================
# Findings: what only the combination of agencies can say
# ======================================================================
def findings(ctx: Context, vehicles: List[Dict], people: List[Dict], ref: date, partb=None) -> List[Dict]:
    out = []

    def add(kind, plate, text, severity, evidence, sources):
        out.append({"kind": kind, "plate": plate, "text": text, "severity": severity, "evidence": evidence,
                    "sources": sorted(set(sources))})

    by_plate = defaultdict(lambda: defaultdict(list))
    for item in ctx.store.values():
        for p in plates_of(ctx, item):
            by_plate[p][(item["node"], item["table"])].append(item)
    for v in vehicles:
        P = v["plate"]
        rows = by_plate.get(P, {})
        firs = rows.get(("police", "fir"), [])
        thefts = [f for f in firs if "theft" in str(f["data"].get("offence_head", "")).lower()]
        reg = (rows.get(("police", "theft_and_scrap_register")) or [None])[0]
        recovered = _day(reg["data"].get("recovered_on")) if reg else None
        reads = sorted(rows.get(("camera", "anpr_read"), []), key=lambda r: str(r["data"].get("observed_on")))
        challans = rows.get(("police", "challan"), [])
        claims = rows.get(("insurance", "claim"), [])
        if thefts:
            t = thefts[0]["data"]
            stolen_on = _day(t.get("occurred_at"))
            after = [r for r in reads if _day(r["data"].get("observed_on")) and _day(r["data"]["observed_on"]) > stolen_on
                     and not (recovered and _day(r["data"]["observed_on"]) >= recovered)]
            if after:
                last = after[-1]["data"]
                add("seen_after_theft", P, f"{P} was seen {len(after)} time(s) by cameras after it was reported "
                    f"stolen on {stolen_on} ({t.get('fir_no')}); last at {last.get('gantry_location')} on "
                    f"{str(last.get('observed_on'))[:16]}.", "alert",
                    [f"police.fir:{t.get('fir_no')}"] + [f"camera.anpr_read:{r['data'].get('read_id')}" for r in after[:6]],
                    ["police", "camera"])
            ch_after = [c for c in challans if _day(c["data"].get("issued_at")) and _day(c["data"]["issued_at"]) > stolen_on
                        and not (recovered and _day(c["data"]["issued_at"]) >= recovered)]
            if ch_after:
                add("challan_after_theft", P, f"{len(ch_after)} challan(s) were issued to {P} after the theft, "
                    f"e.g. {ch_after[0]['data'].get('challan_no')} at {ch_after[0]['data'].get('place')}.", "alert",
                    [f"police.challan:{c['data'].get('challan_no')}" for c in ch_after[:6]], ["police"])
            for c in claims:
                d = c["data"]
                if d.get("loss_type") == "Theft" and d.get("claim_status") == "Settled" and d.get("closed_on"):
                    closed = _day(d["closed_on"])
                    later = [r for r in reads if _day(r["data"].get("observed_on")) and _day(r["data"]["observed_on"]) > closed]
                    later_ch = [x for x in challans if _day(x["data"].get("issued_at")) and _day(x["data"]["issued_at"]) > closed]
                    if later or later_ch:
                        add("claim_settled_vehicle_seen", P, f"The insurer settled theft claim {d.get('claim_no')} for "
                            f"{rupees(d.get('settled_amount'))} on {closed}, yet {P} was seen {len(later)} time(s) and "
                            f"challaned {len(later_ch)} time(s) afterwards: a cloned plate or a false claim.",
                            "alert", [f"insurance.claim:{d.get('claim_no')}"] +
                            [f"camera.anpr_read:{r['data'].get('read_id')}" for r in later[:4]], ["insurance", "camera", "police"])
            if reg and recovered and _day(t.get("registered_at")) and recovered < _day(t.get("registered_at")):
                add("recovered_before_reported", P, f"The police register says {P} was recovered on {recovered}, "
                    f"before the FIR {t.get('fir_no')} was registered ({str(t.get('registered_at'))[:10]}).",
                    "warn", [f"police.fir:{t.get('fir_no')}"], ["police"])
        det = (rows.get(("rto", "registration_detail")) or [None])[0]
        if det and reg:
            status = det["data"].get("rc_status")
            if reg["data"].get("shredded") and status == "Active":
                add("rto_not_updated", P, f"The police scrapped {P} (certificate {reg['data'].get('shred_cert')}) but the "
                    f"RTO record is still Active.", "warn", [f"rto.registration_detail:{P}"], ["rto", "police"])
            if reg["data"].get("reported_stolen") and not recovered and status == "Active":
                add("rto_not_updated", P, f"{P} is reported stolen ({reg['data'].get('case_ref')}) but the RTO has no "
                    f"theft intimation; its status is Active.", "warn", [f"rto.registration_detail:{P}"], ["rto", "police"])
        # insurance on the day of an event
        pols = [(sorted([str(p["data"].get("cover_from")), str(p["data"].get("cover_upto"))]), p["data"])
                for p in rows.get(("insurance", "motor_policy"), [])]
        for f in firs:
            if "theft" in str(f["data"].get("offence_head", "")).lower():
                continue
            day = str(f["data"].get("occurred_at"))[:10]
            if not any(lo <= day <= hi for (lo, hi), _ in pols):
                add("uninsured_at_event", P, f"{P} had no insurance cover on {day}, the day of "
                    f"{f['data'].get('fir_no')} ({f['data'].get('offence_head')}).", "warn",
                    [f"police.fir:{f['data'].get('fir_no')}"], ["police", "insurance"])
        # pending challans
        pend = [c["data"] for c in challans if c["data"].get("challan_status") in ("Pending", "Sent to virtual court")]
        if pend:
            court = sum(1 for c in pend if c["challan_status"] == "Sent to virtual court")
            oldest = min(str(c["issued_at"])[:10] for c in pend)
            add("pending_challans", P, f"{rupees(sum(int(c['fine_inr'] or 0) for c in pend))} pending across "
                f"{len(pend)} challan(s), the oldest from {oldest}" + (f"; {court} sent to the virtual court" if court else "")
                + ".", "warn", [f"police.challan:{c['challan_no']}" for c in pend[:8]], ["police"])
        # claims citing an FIR
        for c in claims:
            ref_text = c["data"].get("police_report_no")
            if not ref_text:
                continue
            std = rdr.standardise_fir_ref(ref_text)
            fir = next((f for f in ctx.get("police", "fir") if f["data"].get("fir_no") == std.get("fir")), None)
            if not std.get("fir"):
                add("claim_fir_unreadable", P, f"Claim {c['data'].get('claim_no')} cites '{ref_text}', which reads as no "
                    f"FIR number.", "info", [f"insurance.claim:{c['data'].get('claim_no')}"], ["insurance"])
            elif fir:
                fir_plates = plates_of(ctx, fir)
                loss, occ = _day(c["data"].get("loss_date")), _day(fir["data"].get("occurred_at"))
                if fir_plates and P not in fir_plates:
                    add("claim_fir_mismatch", P, f"Claim {c['data'].get('claim_no')} cites {std['fir']}, but that FIR "
                        f"names {', '.join(fir_plates)}, not {P}.", "alert",
                        [f"insurance.claim:{c['data'].get('claim_no')}", f"police.fir:{std['fir']}"], ["insurance", "police"])
                elif loss and occ and abs((loss - occ).days) > 2:
                    add("claim_fir_date", P, f"Claim {c['data'].get('claim_no')} gives the loss date {loss}; FIR "
                        f"{std['fir']} says {occ}.", "warn", [f"insurance.claim:{c['data'].get('claim_no')}"],
                        ["insurance", "police"])
                else:
                    add("claim_fir_confirmed", P, f"Claim {c['data'].get('claim_no')} ('{ref_text}') is FIR {std['fir']} "
                        f"(rule {std['rule']}), registered for this vehicle on {str(fir['data'].get('occurred_at'))[:10]}.",
                        "info", [f"insurance.claim:{c['data'].get('claim_no')}", f"police.fir:{std['fir']}"],
                        ["insurance", "police"])
        # PUC
        certs = [x["data"] for x in rows.get(("mot", "certificate"), []) if x["data"].get("certificate_kind") == "PUC"]
        if certs:
            latest = max(certs, key=lambda c: str(c.get("valid_until")))
            if str(latest.get("valid_until")) < ref.isoformat():
                add("puc_expired", P, f"The last PUC certificate of {P} expired on {latest.get('valid_until')}.", "warn",
                    [f"mot.certificate:{latest.get('certificate_no')}"], ["mot"])
        for c in challans:
            if c["data"].get("offence_code") == "NOPUC":
                day = str(c["data"].get("issued_at"))[:10]
                valid = [x for x in certs if str(x.get("valid_from")) <= day <= str(x.get("valid_until"))]
                if valid:
                    add("challan_contradicted", P, f"Challan {c['data'].get('challan_no')} says no valid PUC on {day}, "
                        f"but certificate {valid[0].get('certificate_no')} was valid that day.", "warn",
                        [f"police.challan:{c['data'].get('challan_no')}"], ["police", "mot"])
        # camera-generated challans the matcher thinks belong to another vehicle
        if partb is not None and getattr(partb, "ready", False):
            for c in challans:
                rid = c["data"].get("evidence_read_id")
                if not rid:
                    continue
                res = _partb_resolution(partb, rid)
                if res and res.get("candidates"):
                    top = res["candidates"][0]
                    if top["plate"] != P and top["probability"] >= 0.5:
                        add("challan_misread", P, f"Challan {c['data'].get('challan_no')} rests on camera read {rid}; the "
                            f"Part B matcher puts that read on {top['plate']} (p={top['probability']:.2f}), not {P}.",
                            "alert", [f"police.challan:{c['data'].get('challan_no')}", f"camera.anpr_read:{rid}"],
                            ["police", "camera"])
        for msg in v.get("conflicts", []):
            add("description_conflict", P, f"{P}: {msg}.", "warn", [], v.get("agencies", []))
    for fv in ctx.get("police", "fir_vehicle"):
        d = fv["data"]
        if plate_of(d.get("vehicle_no")) or not d.get("vehicle_desc"):
            continue
        pats = partial_patterns(d["vehicle_desc"])
        fir = next((f["data"] for f in ctx.find("police", "fir", "fir_no", d.get("fir_no"))), None)
        if not pats or not fir:
            continue
        t0 = datetime.fromisoformat(str(fir["occurred_at"])[:19])
        for r in ctx.get("camera", "anpr_read"):
            rd = r["data"]
            when = datetime.fromisoformat(str(rd.get("observed_on"))[:19])
            mark = plate_of(rd.get("observed_mark"))
            if not mark or not (t0 <= when <= t0 + timedelta(minutes=90)):
                continue
            if any(p["regex"].match(mark) for p in pats):
                add("possible_offender", mark, f"{d.get('fir_no')} is a hit-and-run; the witness saw "
                    f"'{pats[0]['text']}'. Camera read {rd.get('read_id')} at {rd.get('gantry_location')}, "
                    f"{int((when - t0).total_seconds() // 60)} min later, shows {mark}, which fits.",
                    "alert", [f"police.fir:{d.get('fir_no')}", f"camera.anpr_read:{rd.get('read_id')}"],
                    ["police", "camera"])
    for p in people:
        if len(p["vehicles"]) > 1:
            add("person_links_vehicles", None, f"{p['name']} is tied to {len(p['vehicles'])} vehicles: "
                f"{', '.join(p['vehicles'][:5])}.", "info", [r["key"] for r in p["records"][:4]], p["agencies"])
        if len(p["agencies"]) > 1:
            add("same_person", None, f"{p['name']} is one person across {', '.join(p['agencies'])}"
                + (f" (also written {', '.join(p['aliases'][:3])})" if p["aliases"] else "") + ".", "info",
                [r["key"] for r in p["records"][:4]], p["agencies"])
    order = {"alert": 0, "warn": 1, "info": 2}
    out.sort(key=lambda f: order.get(f["severity"], 3))
    return out


def _partb_resolution(partb, read_id):
    """What the Part B matcher makes of one camera read, or None."""
    try:
        for r in partb.engine.tables.get("camera", []):
            if str(r.get("_key")) == str(read_id):
                return partb.engine.resolution(r)["res"]
    except Exception:                                               # noqa: BLE001
        return None
    return None


# ======================================================================
# Relationships for the graph
# ======================================================================
def relationships(ctx: Context, people: List[Dict], vehicles: List[Dict]) -> Dict:
    nodes, edges = {}, []

    def node(nid, kind, label, score=0.0):
        if nid not in nodes:
            nodes[nid] = {"id": nid, "kind": kind, "label": label, "score": score}
        nodes[nid]["score"] = max(nodes[nid]["score"], score)

    for v in vehicles[:30]:
        node(f"v:{v['plate']}", "vehicle", v["plate"], v["score"])
    rec_to_person = {}
    for p in people[:30]:
        node(p["id"], "person", p["name"], p["score"])
        for r in p["records"]:
            rec_to_person[r["key"]] = p["id"]
    for r in ctx.get("rto", "ownership"):
        pid = rec_to_person.get(f"rto.owner:{r['data'].get('owner_id')}")
        plate = plate_text.normalise(r["data"].get("registration_mark") or "")
        if pid and f"v:{plate}" in nodes:
            edges.append({"from": pid, "to": f"v:{plate}", "rel": "OWNS" if not r["data"].get("owned_until") else "OWNED",
                          "source": "rto"})
    for r in ctx.get("insurance", "policy_holding"):
        pid = rec_to_person.get(f"insurance.policyholder:{r['data'].get('holder_ref')}")
        for plate in plates_of(ctx, r):
            if pid and f"v:{plate}" in nodes:
                edges.append({"from": pid, "to": f"v:{plate}", "rel": "INSURES", "source": "insurance"})
    for r in ctx.get("insurance", "claim"):
        cid = f"c:{r['data'].get('claim_no')}"
        node(cid, "claim", r["data"].get("claim_no"), r["score"])
        for plate in plates_of(ctx, r):
            if f"v:{plate}" in nodes:
                edges.append({"from": f"v:{plate}", "to": cid, "rel": "CLAIMED", "source": "insurance"})
        std = rdr.standardise_fir_ref(r["data"].get("police_report_no")).get("fir") if r["data"].get("police_report_no") else None
        if std:
            node(f"f:{std}", "fir", std, r["score"])
            edges.append({"from": cid, "to": f"f:{std}", "rel": "CITES", "source": "insurance+police"})
    for r in ctx.get("police", "fir"):
        fid = f"f:{r['data'].get('fir_no')}"
        node(fid, "fir", r["data"].get("fir_no"), r["score"])
    for r in ctx.get("police", "fir_vehicle"):
        plate = plate_text.normalise(r["data"].get("vehicle_no") or "")
        fid = f"f:{r['data'].get('fir_no')}"
        if fid in nodes and f"v:{plate}" in nodes:
            edges.append({"from": f"v:{plate}", "to": fid, "rel": r["data"].get("vehicle_role", "INVOLVED").upper(),
                          "source": "police"})
    for r in ctx.get("police", "fir_party"):
        pid = rec_to_person.get(f"police.person:{r['data'].get('person_id')}")
        fid = f"f:{r['data'].get('fir_no')}"
        if pid and fid in nodes:
            edges.append({"from": pid, "to": fid, "rel": r["data"].get("party_role", "PARTY").upper(), "source": "police"})
    n_ch = defaultdict(int)
    for r in ctx.get("police", "challan"):
        for plate in plates_of(ctx, r):
            n_ch[plate] += 1
    for plate, n in n_ch.items():
        if f"v:{plate}" in nodes:
            node(f"ch:{plate}", "challans", f"{n} challan{'s' if n > 1 else ''}", 0.3)
            edges.append({"from": f"v:{plate}", "to": f"ch:{plate}", "rel": "CHALLANED", "source": "police"})
    seen = defaultdict(set)
    for r in ctx.get("camera", "anpr_read"):
        for plate in plates_of(ctx, r):
            seen[plate].add(r["data"].get("gantry_location"))
    for plate, gs in seen.items():
        for g in gs:
            if f"v:{plate}" in nodes and g:
                node(f"g:{g}", "gantry", g, 0.2)
                edges.append({"from": f"v:{plate}", "to": f"g:{g}", "rel": "SEEN_AT", "source": "camera"})
    uniq = {(e["from"], e["to"], e["rel"]): e for e in edges}
    return {"nodes": list(nodes.values()), "edges": list(uniq.values())}


def assemble(store: Dict, ref: date, partb=None) -> Dict:
    ctx = Context(store)
    ppl = entity.resolve_people(store, ref)
    veh = entity.resolve_vehicles(store)
    tl = timeline(ctx)
    fnd = findings(ctx, veh["vehicles"], ppl["people"], ref, partb)
    rel = relationships(ctx, ppl["people"], veh["vehicles"])
    by_node = defaultdict(lambda: defaultdict(int))
    for item in store.values():
        by_node[item["node"]][item["table"]] += 1
    return {"vehicles": veh["vehicles"], "vehicle_links": veh["links"], "people": ppl["people"],
            "matching": {"decisions": ppl["decisions"][:200], "blocking": ppl["blocking"]},
            "timeline": tl, "findings": fnd, "graph": rel,
            "tables": {n: dict(t) for n, t in by_node.items()}}
