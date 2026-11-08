"""
A natural-language question -> the structured query the mediator federates.

The words are tagged by the QUESTION Ripple Down Rules tree (rdr.py). This
module reads the tags as a sequence -- the lecture's sub-pattern idea applied
to a question instead of an address -- and assembles the seed:

    keys       plates, FIR / challan / claim / policy numbers, phones, names
    filters    make, model, colour, body type, place
    intents    theft, accident, challan, claim, sighting, inspection, ...
    status     pending / paid / settled / repudiated / ... , per intent
    window     from / to dates, relative to the data's reference date
    relations  "after the theft" and the like, checked across sources later

The form on the Phase 3 page builds the same seed directly (seed_from_form).
"""
from __future__ import annotations

import calendar
import re
from datetime import date, timedelta
from typing import Dict, List, Optional

from matching import plate_text

from . import lexicon as L
from . import rdr

INTENT_ORDER = ("theft", "accident", "challan", "claim", "insurance", "sighting", "inspection",
                "ownership", "loan", "recovery", "scrap", "news")


def _month_range(year: int, month: int):
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _parse_date(text: str) -> Optional[date]:
    text = text.strip()
    m = re.fullmatch(r"((?:19|20)\d{2})-(\d{2})-(\d{2})", text)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.fullmatch(r"(\d{1,2})[/\.-](\d{1,2})[/\.-]((?:19|20)?\d{2})", text)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y = y + 2000 if y < 100 else y
        try:
            return date(y, mo, d)
        except ValueError:
            return None
    return None


def _point(tokens, i, ref: date):
    """A date expression starting at token i: (from, to, tokens used) or None."""
    t = tokens[i]
    if t.tag == "DATE":
        d = _parse_date(t.text)
        return (d, d, 1) if d else None
    if t.tag == "MONTH":
        month = int(t.dicts["MONTH"])
        if i + 1 < len(tokens) and tokens[i + 1].tag == "YEAR":
            year = int(tokens[i + 1].text)
            lo, hi = _month_range(year, month)
            return lo, hi, 2
        year = ref.year if month <= ref.month else ref.year - 1
        lo, hi = _month_range(year, month)
        return lo, hi, 1
    if t.tag == "YEAR":
        y = int(t.text)
        return date(y, 1, 1), date(y, 12, 31), 1
    if t.tag == "RELTIME" and t.low in ("today", "yesterday"):
        d = ref if t.low == "today" else ref - timedelta(days=1)
        return d, d, 1
    return None


def _relative(tokens, i, ref: date):
    """'last 30 days', 'past 6 months', 'last month', 'this year' at token i."""
    t = tokens[i]
    if t.tag != "RELTIME" or t.low not in ("last", "past", "previous", "this"):
        return None
    n, j = 1, i + 1
    if j < len(tokens) and tokens[j].kind == "NUM":
        n, j = int(tokens[j].text), j + 1
    if j >= len(tokens):
        return None
    unit = tokens[j].low.rstrip("s")
    if unit not in ("day", "week", "month", "year"):
        return None
    if t.low == "this":
        lo = {"day": ref, "week": ref - timedelta(days=ref.weekday()), "month": ref.replace(day=1),
              "year": ref.replace(month=1, day=1)}[unit]
        return lo, ref, j - i + 1
    days = {"day": 1, "week": 7, "month": 30, "year": 365}[unit] * n
    return ref - timedelta(days=days), ref, j - i + 1


def parse(question: str, ref: date, rules: rdr.RuleBase = None) -> Dict:
    rules = rules or rdr.RULES
    tokens = rdr.tokenize(question or "")
    rules.trees["QUESTION"].label(tokens)
    for t in tokens:                                   # concrete tags from generic conclusions
        if t.tag == "@kind":
            t.tag = t.kind
        elif t.tag == "INTENT":
            t.tag = f"INTENT:{t.dicts.get('INTENT')}"
        elif t.tag == "STATUS":
            t.tag = f"STATUS:{t.dicts.get('STATUS')}"
    seed = {"question": question, "keys": {}, "filters": {}, "intents": [], "status": {}, "window": None,
            "relations": [], "notes": []}
    keys = seed["keys"]

    def add_key(kind, value):
        keys.setdefault(kind, [])
        if value not in keys[kind]:
            keys[kind].append(value)

    # ---- keys ----
    for t in tokens:
        if t.tag == "PLATE":
            mark = plate_text.normalise(t.text)
            if mark and plate_text.is_valid(mark):
                add_key("plate", mark)
                t.value = mark
            elif mark:
                fixes = plate_text.repair(mark) if hasattr(plate_text, "repair") else []
                cands = [getattr(f, "mark", None) or (f[0] if isinstance(f, (tuple, list)) else None) for f in fixes][:3]
                cands = [c for c in cands if c]
                add_key("plate", mark)
                t.value = mark
                seed["notes"].append(f"{t.text}: not a well-formed plate" +
                                     (f"; it may be {', '.join(cands)}" if cands else ""))
        elif t.tag == "FIR":
            fir = rdr.standardise_fir_ref(t.text).get("fir")
            if fir:
                add_key("fir", fir)
                t.value = fir
        elif t.tag in ("CHALLAN", "CLAIM", "POLICY"):
            add_key(t.tag.lower(), t.text.upper())
            t.value = t.text.upper()
        elif t.tag == "PHONE":
            digits = re.sub(r"\D", "", t.text)[-10:]
            add_key("phone", digits)
            t.value = digits
    # names: runs of PERSON tags
    run: List[str] = []
    for t in tokens + [rdr.Token("", "", "END")]:
        if t.tag == "PERSON":
            run.append(t.text)
        elif run:
            name = " ".join(w if not w.islower() else w.capitalize() for w in run)
            add_key("person", name)
            run = []
    # ---- filters ----
    f = seed["filters"]
    for t in tokens:
        if t.tag == "MODEL":
            f.setdefault("model", t.dicts.get("MODEL"))
        elif t.tag == "MAKE":
            f.setdefault("make", t.dicts.get("MAKE"))
        elif t.tag == "COLOUR":
            f.setdefault("colour", t.dicts.get("COLOUR"))
        elif t.tag == "BODY" and t.dicts.get("BODY") not in (None, "*"):
            f.setdefault("body", t.dicts.get("BODY"))
        elif t.tag == "GANTRY":
            f.setdefault("place", {"type": "gantry", "value": t.dicts.get("GANTRY")})
        elif t.tag == "AREA":
            area, city = t.dicts.get("AREA").split("|")
            f.setdefault("place", {"type": "area", "value": area, "city": city})
        elif t.tag == "CITY":
            f.setdefault("place", {"type": "city", "value": t.dicts.get("CITY")})
    if f.get("model") and not f.get("make"):
        import catalog
        entry = catalog.model_entry(f["model"])
        if entry:
            f["make"] = entry[0]
    # ---- intents and their status ----
    last_intent = None
    pending_status = None
    for t in tokens:
        if t.tag and t.tag.startswith("INTENT:"):
            intent = t.tag.split(":", 1)[1]
            if intent not in seed["intents"]:
                seed["intents"].append(intent)
            last_intent = intent
            if pending_status:
                seed["status"].setdefault(intent, pending_status)
                pending_status = None
        elif t.tag and t.tag.startswith("STATUS:"):
            status = t.tag.split(":", 1)[1]
            if last_intent and last_intent not in seed["status"] and t is not tokens[0]:
                seed["status"][last_intent] = status
            else:
                pending_status = status
    if pending_status:
        target = next((i for i in seed["intents"] if i not in seed["status"]), None)
        if target:
            seed["status"][target] = pending_status
        elif not seed["intents"]:
            seed["notes"].append(f"'{pending_status}' needs something to apply to (challans, claims, ...)")
    # ---- time ----
    i, lo, hi = 0, None, None
    at = None                                   # where the time expression was
    while i < len(tokens):
        t = tokens[i]
        rel = _relative(tokens, i, ref)
        if rel:
            lo, hi, used = rel[0], rel[1], rel[2]
            at = i
            i += used
            continue
        if t.tag == "RELTIME" and t.low in ("since", "after", "from", "before", "till", "until", "to", "between"):
            nxt = tokens[i + 1] if i + 1 < len(tokens) else None
            # "after the theft": a relation between sources, not a date
            j = i + 1
            while j < len(tokens) and tokens[j].low in ("the", "being", "it", "was", "is", "reported", "its", "a"):
                j += 1
            if j < len(tokens) and tokens[j].tag and tokens[j].tag.startswith("INTENT:") and t.low in ("after", "before", "since"):
                rel_name = f"{'before' if t.low == 'before' else 'after'}_{tokens[j].tag.split(':')[1]}"
                if rel_name not in seed["relations"]:
                    seed["relations"].append(rel_name)
                i = j + 1
                continue
            p = _point(tokens, i + 1, ref) if nxt else None
            if p:
                at = i
                if t.low in ("since", "after", "from"):
                    lo = p[0] if t.low != "after" else p[1] + timedelta(days=1)
                    hi = hi or ref
                elif t.low in ("before", "till", "until", "to"):
                    hi = p[1] if t.low != "before" else p[0] - timedelta(days=1)
                elif t.low == "between":
                    lo = p[0]
                    k = i + 1 + p[2]
                    if k < len(tokens) and tokens[k].low in ("and", "to"):
                        q = _point(tokens, k + 1, ref) if k + 1 < len(tokens) else None
                        if q:
                            hi = q[1]
                            i = k + 1 + q[2]
                            continue
                i += 1 + p[2]
                continue
        p = _point(tokens, i, ref)
        if p and not (t.tag == "YEAR" and i > 0 and tokens[i - 1].tag == "MONTH"):
            lo, hi = p[0], p[1]
            at = i
            i += p[2]
            continue
        i += 1
    if lo or hi:
        seed["window"] = {"from": lo.isoformat() if lo else None, "to": hi.isoformat() if hi else None}
        # "pending challans of vehicles stolen in 2026": the year belongs to the theft
        before = [t.tag.split(":", 1)[1] for t in tokens[:at] if t.tag and t.tag.startswith("INTENT:")]
        after = [t.tag.split(":", 1)[1] for t in tokens[at:] if t.tag and t.tag.startswith("INTENT:")]
        seed["window_intent"] = (before or after or [None])[-1 if before else 0]
    seed["tokens"] = [t.as_dict() for t in tokens]
    seed["pattern"] = " ".join((t.tag or "?") for t in tokens if t.tag not in ("STOP", "PUNCT"))
    seed["empty"] = not (keys or seed["filters"] or seed["intents"])
    return seed


def seed_from_form(form: Dict, ref: date) -> Dict:
    """The Phase 3 form: exact keys and checkboxes, no parsing needed."""
    seed = {"question": None, "keys": {}, "filters": {}, "intents": list(form.get("intents") or []),
            "status": dict(form.get("status") or {}), "window": None, "relations": list(form.get("relations") or []),
            "notes": [], "tokens": [], "pattern": "form"}
    for field_name, kind in (("plate", "plate"), ("fir", "fir"), ("challan", "challan"), ("claim", "claim"),
                             ("policy", "policy"), ("phone", "phone"), ("owner", "person")):
        v = (form.get(field_name) or "").strip()
        if not v:
            continue
        if kind == "plate":
            v = plate_text.normalise(v) or v
        elif kind == "fir":
            v = rdr.standardise_fir_ref(v).get("fir") or v
        elif kind in ("challan", "claim", "policy"):
            v = v.upper()
        elif kind == "phone":
            v = re.sub(r"\D", "", v)[-10:]
        seed["keys"][kind] = [v]
    for k in ("make", "model", "colour", "body"):
        if form.get(k):
            seed["filters"][k] = form[k]
    if form.get("place"):
        seed["filters"]["place"] = form["place"]
    if form.get("from") or form.get("to"):
        seed["window"] = {"from": form.get("from") or None, "to": form.get("to") or None}
    seed["empty"] = not (seed["keys"] or seed["filters"] or seed["intents"])
    return seed


EXAMPLES = []          # filled by examples.py from the data, so every example has an answer
