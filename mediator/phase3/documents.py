"""
Search the unstructured data with the query's context, then verify and integrate it.

"Retrieve cheaply at the source, rerank selectively at the mediator."

1. The context becomes a document query: the keys of the entities that matter
   most (plates, FIR, challan, claim and policy numbers, phones, read ids),
   the names of the people resolved across agencies, and words from the
   question and the context (model, colour, places, what happened).
2. Every node searches its own documents (doc_index.py, BM25 with prefix
   filtering, exact and approximate keys) and returns its top k as snippets.
   No document body travels yet.
3. The mediator fetches only those top candidates and verifies each against
   the structured context: does the plate it mentions belong to a vehicle in
   the answer (exactly, within one OCR edit, or as a partial plate a reporter
   printed)? Does the vehicle it describes have the same model and colour? Is
   it dated near an event of that vehicle? Does it name a resolved person?
4. Verified documents are integrated: attached to the vehicle and event they
   are about, with the facts they state compared against the databases --
   agreeing, adding something new, or contradicting.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime
from typing import Dict, List, Optional

from matching import plate_text

from . import integrate, rdr

DOC_NODES = ("police", "insurance", "rto", "camera", "mot", "web")


def _day(v) -> Optional[date]:
    try:
        return date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None


def _edit1(a: str, b: str) -> bool:
    from .entity import _edit1 as e1
    return e1(a, b)


def places_in(text: str) -> set:
    """Localities, gantries, landmarks and roads named in a text, in their standard form."""
    out = set()
    for t in rdr.tokenize(text or "", specials=False):
        for d in ("AREA", "GANTRY", "LANDMARK", "ROAD"):
            if d in t.dicts:
                out.add(t.dicts[d].split("|")[0])
    return out


def build_query(answer: Dict, store: Dict, seed: Dict) -> Dict:
    vehicles = [v for v in answer["vehicles"] if v["score"] >= 0.5][:10]
    keys = defaultdict(set)
    for v in vehicles:
        keys["plate"].add(v["plate"])
    for item in store.values():
        if item["score"] < 0.45:
            continue
        d, t = item["data"], item["table"]
        if t == "fir":
            keys["fir"].add(d.get("fir_no"))
        elif t == "challan":
            keys["challan"].add(d.get("challan_no"))
        elif t == "claim":
            keys["claim"].add(d.get("claim_no"))
        elif t == "motor_policy":
            keys["policy"].add(d.get("policy_ref"))
        elif t == "anpr_read":
            keys["read"].add(str(d.get("read_id")))
    for p in answer["people"]:
        if p["score"] >= 0.45:
            keys["phone"].update(p["phones"][:2])
    terms: Dict[str, float] = {}

    def term(t, w):
        for tok in re.findall(r"[a-z0-9]+", str(t).lower()):
            if len(tok) > 2:
                terms[tok] = max(terms.get(tok, 0), w)
    for p in answer["people"][:6]:
        if p["score"] >= 0.45:
            term(p["name"], 0.8)
    for v in vehicles[:4]:
        term(v.get("model") or "", 0.6)
        term(v.get("colour") or "", 0.3)
    for intent in seed.get("intents", []):
        term({"theft": "stolen theft", "accident": "accident hit injured", "challan": "challan fine",
              "claim": "claim surveyor", "sighting": "seen spotted", "inspection": "puc fitness",
              "recovery": "recovered", "news": "police"}.get(intent, intent), 0.7)
    for item in store.values():
        if item["table"] == "fir" and item["score"] >= 0.5:
            place = str(item["data"].get("occurrence_place") or "").split(",")
            term(place[-2] if len(place) > 1 else place[0], 0.4)
    return {"keys": {k: sorted(x for x in v if x) for k, v in keys.items() if v},
            "terms": [[t, w] for t, w in sorted(terms.items(), key=lambda x: -x[1])[:16]],
            "window": None, "k": 8}


def search_all(nodes, query: Dict, pool) -> Dict:
    def one(n):
        try:
            res = nodes.call(n, "POST", "/search", query, timeout=(4, 20))
            return n, res, None
        except Exception as exc:                                    # noqa: BLE001
            return n, None, str(exc)
    out = {}
    for n, res, err in pool.map(one, DOC_NODES):
        out[n] = {"ok": bool(res and res.get("success")), "results": (res or {}).get("results", []),
                  "stats": (res or {}).get("stats", {}), "error": err or (res or {}).get("error")}
    return out


def fetch_text(nodes, node: str, doc_id: str) -> Optional[Dict]:
    try:
        res = nodes.call(node, "GET", f"/doc/{doc_id}", timeout=(4, 10))
        return res.get("doc") if res.get("success") else None
    except Exception:                                               # noqa: BLE001
        return None


# ======================================================================
# Verification and integration
# ======================================================================
def verify(doc: Dict, cand: Dict, answer: Dict, store: Dict, ctx: integrate.Context, bm25_norm: float) -> Dict:
    text = doc.get("text") or ""
    up = text.upper()
    vehicles = {v["plate"]: v for v in answer["vehicles"]}
    evidence, score = [], 0.0
    about = set()
    doc_plates = [k["key_value"] for k in doc.get("keys", []) if k["key_type"] == "plate"]
    for p in doc_plates:
        if p in vehicles:
            w = 1.0 * max(0.5, vehicles[p]["score"])
            score += w
            about.add(p)
            evidence.append(f"names {p} exactly")
        else:
            near = [v for v in vehicles if _edit1(p, v)]
            if near:
                score += 0.55
                about.add(near[0])
                evidence.append(f"'{p}' is one character from {near[0]} (OCR or typing slip)")
    partials = integrate.partial_patterns(text)
    for pat in partials:
        for p in vehicles:
            if pat["regex"].match(p) and p not in about:
                score += 0.45
                about.add(p)
                evidence.append(f"partial plate '{pat['text']}' fits {p}")
    keyhits = defaultdict(set)
    for k in doc.get("keys", []):
        keyhits[k["key_type"]].add(k["key_value"])
    for ktype, col, table in (("fir", "fir_no", "fir"), ("challan", "challan_no", "challan"),
                              ("claim", "claim_no", "claim"), ("policy", "policy_ref", "motor_policy")):
        for v in keyhits.get(ktype, ()):
            rows = [r for r in store.values() if r["table"] == table and str(r["data"].get(col)) == v]
            if rows:
                score += 0.9
                evidence.append(f"cites {table.replace('_', ' ')} {v}")
                for r in rows:
                    about.update(integrate.plates_of(ctx, r))
    for v in keyhits.get("read", ()):
        rows = [r for r in store.values() if r["table"] == "anpr_read" and str(r["data"].get("read_id")) == v]
        if rows:
            score += 0.7
            evidence.append(f"cites camera read {v}")
            for r in rows:
                about.update(integrate.plates_of(ctx, r))
    phones = {ph for p in answer["people"] for ph in p["phones"]}
    for v in keyhits.get("phone", ()):
        if v in phones:
            score += 0.6
            evidence.append("gives the phone number of a person in the answer")
    low = text.lower()
    for p in answer["people"][:8]:
        toks = [t for t in re.split(r"\s+", p["name"].lower()) if len(t) > 2]
        if len(toks) >= 2 and all(t in low for t in toks):
            score += 0.5
            evidence.append(f"names {p['name']}")
            about.update(p["vehicles"][:2])
    # the vehicle it describes, against the vehicle it seems to be about
    std = rdr.standardise_vehicle(text[:400])
    created = _day(doc.get("created_at"))
    # A plate, partial plate or record number the context does not hold means the
    # document is about another vehicle: it is never attached by its description.
    cited = [k for k in doc.get("keys", []) if k["key_type"] in ("plate", "fir", "claim", "challan", "policy", "read")]
    if not about and not cited and not partials and std.get("model") and created:
        # No key at all (a news report rarely prints the plate): the same model,
        # at a place where that vehicle had an event, within a week of it.
        doc_places = places_in(text)
        for v in answer["vehicles"]:
            if v["score"] < 0.5 or v.get("model") != std["model"]:
                continue
            for e in answer["timeline"]:
                if v["plate"] not in e["plates"] or e["kind"] not in ("fir", "claim", "challan", "sighting"):
                    continue
                when = _day(e["when"])
                if not when or abs((created - when).days) > 7:
                    continue
                shared = doc_places & places_in(f"{e['title']} {e['detail'] or ''}")
                if shared:
                    about.add(v["plate"])
                    score += 0.95
                    evidence.append(f"no plate, but a {std['model']} at {sorted(shared)[0]}, "
                                    f"{abs((created - when).days)} day(s) from: {e['title']}")
                    break
            if about:
                break
    doc_models = set(std.get("models") or [])
    known = [vehicles[p]["model"] for p in about if vehicles.get(p, {}).get("model")]
    if doc_models and known:
        same = doc_models & set(known)
        if same:
            score += 0.25
            evidence.append(f"describes a {sorted(same)[0]}, as registered")
        else:
            score -= 0.6
            evidence.append(f"describes a {sorted(doc_models)[0]}, not the registered {known[0]}")
    # dated near an event of that vehicle
    if created and about:
        days = []
        for e in answer["timeline"]:
            if set(e["plates"]) & about and _day(e["when"]):
                days.append(abs((created - _day(e["when"])).days))
        if days and min(days) <= 7:
            score += 0.25
            evidence.append(f"dated {min(days)} day(s) from an event of the vehicle")
    score += 0.35 * bm25_norm
    verified = score >= 0.9 and bool(about)
    return {"score": round(score, 3), "verified": verified, "about": sorted(about), "evidence": evidence,
            "vehicle_described": {k: v for k, v in std.items() if k in ("make", "model", "colour")}}


def facts(doc: Dict, about: List[str], store: Dict, ctx: integrate.Context) -> List[Dict]:
    """What the document says, compared with what the databases say."""
    text = doc.get("text") or ""
    out = []
    low = text.lower()
    keys = defaultdict(set)
    for k in doc.get("keys", []):
        keys[k["key_type"]].add(k["key_value"])
    for ch in keys.get("challan", ()):
        row = next((r["data"] for r in store.values() if r["table"] == "challan" and r["data"].get("challan_no") == ch), None)
        if not row:
            continue
        says_paid = "paid" in low and "unpaid" not in low
        says_pending = "pending" in low
        if says_paid and says_pending and row.get("challan_status") in ("Pending", "Sent to virtual court"):
            out.append({"fact": f"owner says challan {ch} was paid, but the police record says "
                                f"{row.get('challan_status')}", "verdict": "contradicts"})
        elif says_paid and says_pending and row.get("challan_status") == "Paid":
            out.append({"fact": f"owner says challan {ch} still shows pending; the police record shows it paid on "
                                f"{row.get('paid_on')}", "verdict": "explains"})
        elif "status:" in low:
            m = re.search(r"status:\s*([a-z ]+)", low)
            if m and row.get("challan_status") and m.group(1).strip()[:6] != row["challan_status"].lower()[:6]:
                out.append({"fact": f"notice printed status '{m.group(1).strip()}'; now {row['challan_status']}",
                            "verdict": "updated"})
        if any(w in low for w in ("wrong", "misread", "not even", "does not exist")):
            out.append({"fact": f"disputes challan {ch} as a camera misread (read {row.get('evidence_read_id')})",
                        "verdict": "new"})
    for fir in keys.get("fir", ()):
        row = next((r["data"] for r in store.values() if r["table"] == "fir" and r["data"].get("fir_no") == fir), None)
        if row:
            out.append({"fact": f"refers to {fir} ({row.get('offence_head')}, {str(row.get('occurred_at'))[:10]})",
                        "verdict": "agrees"})
    if any(w in low for w in ("saw ", "spotted", "went past", "seen near")):
        out.append({"fact": "a sighting reported by a member of the public", "verdict": "new"})
    m = re.search(r"OCR of the photographed plate:\s*([A-Z0-9]+)", text)
    if m and about:
        read = m.group(1)
        out.append({"fact": f"the photographed plate reads {read}",
                    "verdict": "agrees" if read in about else "near miss (OCR)"})
    return out


def run(nodes, pool, answer: Dict, store: Dict, seed: Dict) -> Dict:
    query = build_query(answer, store, seed)
    results = search_all(nodes, query, pool)
    ctx = integrate.Context(store)
    cands = []
    for n, res in results.items():
        if not res["results"]:
            continue
        top = max(r["score"] for r in res["results"]) or 1.0
        for r in res["results"]:
            cands.append((n, r, r["score"] / top))
    fetched = {}

    def get(item):
        n, r, _ = item
        return (n, r["doc_id"]), fetch_text(nodes, n, r["doc_id"])
    for key, doc in pool.map(get, cands):
        fetched[key] = doc
    integrated, unverified = [], []
    for n, r, norm in cands:
        doc = fetched.get((n, r["doc_id"]))
        if not doc:
            continue
        v = verify(doc, r, answer, store, ctx, norm)
        item = {"node": n, "doc_id": r["doc_id"], "kind": r["kind"], "title": r["title"], "created_at": r["created_at"],
                "mime": r["mime"], "ocr_conf": r.get("ocr_conf"), "snippet": r["snippet"], "node_score": r["score"],
                "matched_keys": r["matched_keys"], "matched_terms": r["matched_terms"], **v}
        if v["verified"]:
            item["facts"] = facts(doc, v["about"], store, ctx)
            integrated.append(item)
        else:
            unverified.append(item)
    integrated.sort(key=lambda d: -d["score"])
    unverified.sort(key=lambda d: -d["score"])
    return {"query": query, "by_node": {n: {"ok": r["ok"], "returned": len(r["results"]), "stats": r["stats"],
                                            "error": r["error"]} for n, r in results.items()},
            "integrated": integrated, "unverified": unverified[:12],
            "stats": {"candidates": len(cands), "fetched": sum(1 for d in fetched.values() if d),
                      "integrated": len(integrated)}}
