"""
Example questions chosen from the data, so every example has an answer.

Written to phase3/examples.json at build time (and shipped); the Phase 3 page
offers them as one-click questions. Each comes with what it demonstrates.
"""
from __future__ import annotations

import json
import os
import sqlite3
from collections import Counter, defaultdict
from typing import Dict, List

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "phase3", "examples.json")


def pick(here: str = HERE) -> List[Dict]:
    with open(os.path.join(here, "gt_phase3.json")) as fh:
        g3 = json.load(fh)
    with open(os.path.join(here, "ground_truth.json")) as fh:
        gt = json.load(fh)
    fleet = gt["vehicles"]
    vehicles = g3["vehicles"]
    out: List[Dict] = []

    def plate_words(p):
        from matching import plate_text
        return plate_text.format_as(p, "spaced")

    # 1. the richest vehicle: an accident with a claim, challans, sightings, inspections
    def richness(p):
        v = vehicles[p]
        return (bool(v.get("firs")) + bool(v.get("claims")) + bool(v.get("challans")) + bool(v.get("inspections"))
                + bool(v.get("policies")), len(v.get("owners", [])), len(v.get("challans", [])))
    acc = [p for p, v in vehicles.items() if any(g3["firs"].get(f, {}).get("kind") == "accident"
                                                    and len(g3["firs"][f]["vehicles"]) > 1 for f in v.get("firs", []))
           and v.get("claims")]
    if acc:
        p = max(acc, key=richness)
        out.append({"q": f"Everything about {plate_words(p)}",
                    "shows": "one plate federated to five agencies; the accident brings in the other vehicle and its owner"})
    # 2. a stolen model seen after the theft
    seen = Counter()
    for c in g3["conflicts"]:
        if c["kind"] == "seen_after_theft" and c["plate"] in fleet:
            seen[fleet[c["plate"]]["model"]] += 1
    if seen:
        model = seen.most_common(1)[0][0]
        out.append({"q": f"Stolen {model} cars seen on cameras after the theft",
                    "shows": "no key: thefts (police) semi-joined with the model (RTO), then a condition across police and camera"})
    # 3. pending challans of stolen vehicles
    out.append({"q": "Pending challans of stolen vehicles",
                "shows": "the most selective condition runs first and its plates restrict the other node"})
    # 4. accidents at a gantry with claims
    by_g = Counter()
    for f, info in g3["firs"].items():
        if info["kind"] == "accident" and any(g3["claims"][c].get("fir") == f for c in g3["claims"]):
            for g in ("NH-48", "Ring Road", "Outer Ring Road", "DND", "Yamuna", "Western Express", "Electronic City",
                      "Ajmer Road", "NH-24", "Airport"):
                if g.lower() in info["place"].lower():
                    by_g[g] += 1
    if by_g:
        g = by_g.most_common(1)[0][0]
        out.append({"q": f"Accidents on {g} with insurance claims",
                    "shows": "police and insurance joined through the FIR number the insurer typed its own way"})
    # 5. owner and insurance of an FIR
    firs = [f for f, info in g3["firs"].items() if info["kind"] == "accident" and len(info["vehicles"]) > 1]
    if firs:
        f = sorted(firs)[0]
        out.append({"q": f"Who owned the vehicles in {f} and were they insured?",
                    "shows": "an FIR number starts at the police; owners come from the RTO, cover from the insurer"})
    # 6. a person by name
    pend = Counter()
    for no, ch in g3["challans"].items():
        if ch.get("true_plate") in g3["current_owner"]:
            pend[g3["current_owner"][ch["true_plate"]]] += 1
    if pend:
        pid = pend.most_common(1)[0][0]
        name = g3["persons_truth"][pid]["name"]
        out.append({"q": f"Pending challans of {name}",
                    "shows": "a name is matched at each node (blocking + Jaro-Winkler), then resolved across agencies"})
    # 7. a challan from a camera misread
    mis = [c for c in g3["conflicts"] if c["kind"] == "challan_to_misread_plate" and c.get("registered")]
    if mis:
        out.append({"q": f"Challan {mis[0]['challan']}",
                    "shows": "a camera challan, the read behind it, and the owner's post disputing it"})
    # 8. scrapped vehicles the RTO never heard about
    if any(c["kind"] == "rto_active_but_scrapped" for c in g3["conflicts"]):
        out.append({"q": "Scrapped vehicles", "shows": "police scrapping certificates against RTO status"})
    # 9. a hit and run
    if g3.get("hit_and_run"):
        h = g3["hit_and_run"][0]
        info = g3["firs"][h["fir"]]
        from datetime import date
        d = date.fromisoformat(info["occurred_at"][:10])
        out.append({"q": f"Hit and run near {h['gantry']} in {d:%B %Y}",
                    "shows": "a partial plate in a news appeal, verified against the vehicles in the context"})
    # 10. stolen vehicles with settled theft claims, or any theft claims
    out.append({"q": "Theft claims", "shows": "insurer's theft claims tied to FIRs and to later sightings"})
    return out


def write(here: str = HERE) -> List[Dict]:
    ex = pick(here)
    with open(OUT, "w") as fh:
        json.dump(ex, fh, indent=1)
    return ex


def load() -> List[Dict]:
    try:
        with open(OUT) as fh:
            return json.load(fh)
    except Exception:                                               # noqa: BLE001
        return [{"q": "Everything about DL 28 AT 8650", "shows": "a plate across five agencies"}]


if __name__ == "__main__":
    for e in write():
        print(e["q"], "--", e["shows"])
