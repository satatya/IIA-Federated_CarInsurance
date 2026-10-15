"""
Measure the cleansing engine against the ground truth the generator recorded.

    python -m cleansing.evaluate          (from the mediator folder)

Everything happens on a copy of the five databases in a temporary folder, so
no real record changes. The run:

1. Scan, and score every issue against ground_truth.json.
2. Apply every AUTO fix and re-scan.
3. Settle the remaining reviews the way a person holding the ground truth
   would, then re-scan.
4. Report what is left. The goal is no anomalies.

Writes models/cleansing_eval.json and models/CLEANSING.md.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

DBS = ("rto.db", "insurance.db", "police.db", "camera.db", "mot.db")


def _engine(db_dir, audit_path):
    # a copy of the data is always local, whatever .env says about the nodes
    for k in list(os.environ):
        if k.endswith("_NODE_URL"):
            os.environ.pop(k)
    import node_client
    node_client.reset_clients()
    from schema_matcher import generate_mapping
    from source_gateway import SourceGateway
    from matching.service import MatchService
    from cleansing.audit import AuditLog
    from cleansing.engine import CleansingEngine
    with contextlib.redirect_stdout(io.StringIO()):
        mapping = generate_mapping(db_dir=db_dir, verbose=False)
    return CleansingEngine(SourceGateway(mapping, db_dir), MatchService(), AuditLog(audit_path))


def _new_state(issue):
    return {c["attribute"]: c["new"] for c in issue.get("changes", [])}


def score(engine, report, gt):
    from matching import plate_text
    reg = engine.svc.registry
    issues = defaultdict(list)
    for i in report["issues"] + report["acknowledged"]:
        issues[(i["source"], str(i["key"]))].append(i)
    out = defaultdict(Counter)

    # ---- camera reads ----
    for r in engine.tables["camera"]:
        rid = str(r["_key"])
        g = gt["reads"].get(rid)
        if not g:
            continue
        recorded = plate_text.normalise(r.get("vehicle_mark"))
        if g["kind"] == "junk":
            kind, want = "junk read", ("status", "unreadable")
        elif g["kind"] == "clone":
            kind, want = "cloned plate sighting", ("status", "clone_suspect")
        elif g["true_plate"] not in reg:
            kind, want = "unregistered vehicle sighting", ("status", "unregistered")
        elif recorded != g["true_plate"]:
            kind, want = "OCR misread", ("mark", g["true_plate"])
        else:
            kind, want = "correct read", ("mark", g["true_plate"])
        its = issues.get(("camera", rid), [])
        it = its[0] if its else None
        c = out[kind]
        c["records"] += 1
        if it is None:
            ok = (want[0] == "mark" and recorded == want[1])
            c["untouched_ok" if ok else "missed"] += 1
            continue
        if it["decision"] == "REVIEW":
            offered = any((want[0] == "mark" and o.get("mark") == want[1] and o.get("status") in ("confirmed",)) or
                          (want[0] == "status" and o.get("status") == want[1]) for o in it["options"])
            c["review_truth_offered" if offered else "review_truth_not_offered"] += 1
            continue
        new = _new_state(it)
        mark = plate_text.normalise(new.get("vehicle_mark", r.get("vehicle_mark")))
        status = new.get("quality_status", r.get("quality_status"))
        if want[0] == "mark":
            good = mark == want[1] and status in ("as_recorded", "corrected", "confirmed", None)
        else:
            good = status == want[1]
        if kind == "correct read":
            c["format_only_fix" if good else "false_alarm"] += 1
        else:
            c["auto_correct" if good else "auto_wrong"] += 1

    # ---- insurance ----
    ins = {str(r["_key"]): r for r in engine.tables["insurance"]}
    expected = defaultdict(set)
    for ref, anomalies in gt["insurance"].items():
        for a in anomalies:
            expected[ref].add(a["anomaly"])
            if a["anomaly"] == "typo" and a["true_plate"] not in reg:
                expected[ref].discard("typo")
                expected[ref].add("typo_of_unregistered")
    group_of = {"typo": "plate", "lowercase": "plate", "inverted_dates": "dates", "duplicate": "duplicate",
                "name_variant": "owner", "desc_conflict": "description"}
    doomed = {str(i["key"]) for i in report["issues"] if i["source"] == "insurance" and i["group"] == "duplicate"}
    for ref, r in ins.items():
        its = {i["group"]: i for i in issues.get(("insurance", ref), [])}
        exp = set(expected.get(ref, ()))
        truth = next((a["true_plate"] for a in gt["insurance"].get(ref, []) if a["anomaly"] == "typo"),
                     plate_text.normalise(r.get("vehicle_mark")))
        if truth not in reg or ref in doomed:
            # no registered vehicle to compare particulars with (or the row is a duplicate to remove)
            for a in ("name_variant", "desc_conflict"):
                if a in exp:
                    exp.discard(a)
                    out[f"insurance: {a.replace('_', ' ')}"]["not_applicable_unregistered_or_duplicate"] += 1
        elif not r.get("chassis"):
            exp.add("missing_chassis")
        group_of["missing_chassis"] = "chassis"
        for a in exp:
            if a == "typo_of_unregistered":
                c = out["insurance: mistyped policy of an unregistered vehicle"]
                c["records"] += 1
                it = its.get("plate") or its.get("unregistered")
                c["left_alone" if (it is None or it["decision"] in ("FINDING",) or
                                   (it["decision"] == "AUTO" and it["code"] == "A5")) else
                  ("review" if it["decision"] == "REVIEW" else "auto_wrong")] += 1
                continue
            c = out[f"insurance: {a.replace('_', ' ')}"]
            c["records"] += 1
            it = its.get(group_of[a])
            if it is None:
                c["missed"] += 1
            elif it["decision"] == "REVIEW":
                c["review"] += 1
            elif it["decision"] == "AUTO":
                if a == "typo":
                    want = plate_text.normalise(next(x["true_plate"] for x in gt["insurance"][ref]
                                                     if x["anomaly"] == "typo"))
                    good = plate_text.normalise(_new_state(it).get("vehicle_mark")) == want
                    c["auto_correct" if good else "auto_wrong"] += 1
                else:
                    c["auto_correct"] += 1
        for grp, it in its.items():
            claimed = {group_of.get(a) for a in exp}
            if grp in ("label", "unregistered"):
                continue
            if grp not in claimed and it["decision"] != "FINDING":
                out["insurance: issue on a record with no injected anomaly"][f"{grp}"] += 1
        if "label" in its:
            out["insurance: status label contradicting the dates (rule date_over_label)"]["auto_fix"] += 1

    # ---- police ----
    for key, anomalies in gt["police"].items():
        for a in anomalies:
            c = out["police: plate typo" if a["true_plate"] in reg else "police: record of an unregistered vehicle"]
            c["records"] += 1
            its = {i["group"]: i for i in issues.get(("police", key), [])}
            it = its.get("plate")
            if it is None:
                c["missed"] += 1
            elif it["decision"] == "AUTO" and a["true_plate"] in reg:
                good = plate_text.normalise(_new_state(it).get("vehicle_mark")) == a["true_plate"]
                c["auto_correct" if good else "auto_wrong"] += 1
            else:
                c[it["decision"].lower()] += 1

    # ---- repaints ----
    rto_key = {plate_text.normalise(r.get("vehicle_mark")): str(r["_key"]) for r in engine.tables["rto"]}
    for rp in gt["repaints"]:
        c = out["RTO colour stale after a repaint"]
        c["records"] += 1
        its = {i["group"]: i for i in issues.get(("rto", rto_key.get(rp["plate"])), [])}
        it = its.get("colour")
        if it is None:
            cp = engine.colour_posterior(rp["plate"])
            c["not_enough_sightings" if len(cp["seen"]) < 2 else "missed"] += 1
        else:
            proposal = _new_state(it).get("colour")
            if proposal is None:
                for o in it["options"]:
                    for ch in o.get("changes") or []:
                        proposal = proposal or ch.get("new")
            good = proposal == rp["true_colour"]
            c[("auto_" if it["decision"] == "AUTO" else "review_") + ("correct" if good else "wrong")] += 1
    return {k: dict(v) for k, v in out.items()}


def settle_reviews(engine, report, gt):
    """Answer every open review the way a person holding the ground truth would."""
    from matching import plate_text
    settled = Counter()
    for issue in list(report["issues"]):
        if issue["decision"] != "REVIEW":
            continue
        choice = "keep"
        if issue["source"] == "camera":
            g = gt["reads"].get(str(issue["key"]), {})
            for o in issue["options"]:
                if g.get("kind") == "junk" and o["id"] == "unreadable":
                    choice = o["id"]
                elif g.get("kind") == "clone" and o["id"] == "clone":
                    choice = o["id"]
                elif g.get("kind") == "genuine" and o["id"] == f"plate:{g.get('true_plate')}":
                    choice = o["id"]
                elif g.get("kind") == "genuine" and g.get("true_plate") not in engine.svc.registry \
                        and o["id"] == "unregistered":
                    choice = o["id"]
        elif issue["group"] == "plate":
            truth = None
            if issue["source"] == "insurance":
                truth = next((a["true_plate"] for a in gt["insurance"].get(str(issue["key"]), [])
                              if a["anomaly"] == "typo"), None)
            elif issue["source"] == "police":
                truth = next((a["true_plate"] for a in gt["police"].get(str(issue["key"]), [])
                              if a["anomaly"] == "typo"), None)
            if truth in engine.svc.registry:
                choice = next((o["id"] for o in issue["options"] if o["id"] == f"plate:{truth}"), "keep")
        elif issue["group"] == "colour" and issue["source"] == "rto":
            plate = plate_text.normalise(str(issue["key"]))
            choice = "apply" if any(rp["plate"] == plate for rp in gt["repaints"]) else "keep"
        elif issue["source"] == "insurance" and issue["group"] in ("owner", "description"):
            wanted = {"owner": "name_variant", "description": "desc_conflict"}[issue["group"]]
            injected = any(a["anomaly"] == wanted for a in gt["insurance"].get(str(issue["key"]), []))
            choice = "apply" if injected else "keep"
        else:
            choice = "keep"
        # would the option the UI highlights have been the right answer?
        settled["recommended_right" if issue.get("recommended") == choice else "recommended_wrong"] += 1
        res = engine.review(issue["id"], choice, note="settled by the evaluation from ground truth")
        settled[f"{issue['code']}:{choice.split(':')[0]}:{'ok' if res.get('ok') else 'failed'}"] += 1
    return dict(settled)


def main(argv=None):
    t0 = time.time()
    with open(os.path.join(HERE, "ground_truth.json")) as fh:
        gt = json.load(fh)
    work = tempfile.mkdtemp(prefix="cleanse-eval-")
    try:
        for f in DBS:
            shutil.copy(os.path.join(HERE, f), os.path.join(work, f))
        engine = _engine(work, os.path.join(work, "cleansing.db"))
        first = engine.scan()
        print(f"  first scan: {first['summary']['open_anomalies']} anomalies, "
              f"{first['summary']['open_findings']} findings, {first['summary']['needs_review']} to review "
              f"({first['seconds']}s)")
        scored = score(engine, first, gt)
        applied = engine.apply()
        print(f"  applied {applied['applied']} automatic fixes, {len(applied['failed'])} failed")
        second = engine.last
        t1 = time.time()
        rescan = engine.scan()
        rescan_seconds = round(time.time() - t1, 2)
        settled = Counter()
        current = rescan
        later = 0
        for _ in range(3):                    # settling one review can raise another, or a fix
            if not current["summary"]["needs_review"] and not current["summary"]["auto_fixable"]:
                break
            settled.update(settle_reviews(engine, current, gt))
            later += engine.apply()["applied"]
            current = engine.scan()
        final = current
        settled = dict(settled)
        report = {
            "built": time.strftime("%Y-%m-%d %H:%M"),
            "first_scan": first["summary"], "first_scan_seconds": first["seconds"],
            "detection": scored,
            "applied": {"ok": applied["applied"], "failed": applied["failed"][:10]},
            "after_auto": second["summary"], "rescan_seconds_no_change": rescan_seconds,
            "reviews_settled": settled,
            "applied_after_review": later,
            "final": final["summary"],
            "final_open": [{k: i[k] for k in ("code", "source", "key", "group", "decision", "explanation")}
                           for i in final["issues"] if i["severity"] == "anomaly"][:20],
            "seconds": round(time.time() - t0, 1),
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)
    os.makedirs(os.path.join(HERE, "models"), exist_ok=True)
    with open(os.path.join(HERE, "models", "cleansing_eval.json"), "w") as fh:
        json.dump(report, fh, indent=1, default=str)
    write_markdown(report)
    print(f"  after automatic fixes: {report['after_auto']['open_anomalies']} anomalies "
          f"({report['after_auto']['needs_review']} need review); after review: "
          f"{report['final']['open_anomalies']} anomalies, {report['final']['open_findings']} findings")
    return report


def write_markdown(r):
    L = ["# Cleansing evaluation\n",
         f"Generated by `python -m cleansing.evaluate` on {r['built']}, on a copy of the databases, against the "
         f"anomalies the generator injected (ground_truth.json).\n",
         "## Detection, before anything is changed\n",
         "| Anomaly | Records | Fixed automatically, correctly | Fixed automatically, wrongly | Sent to review | "
         "Missed | Other |", "|---|---|---|---|---|---|---|"]
    for kind, c in sorted(r["detection"].items()):
        n = c.get("records", sum(c.values()))
        other = {k: v for k, v in c.items() if k not in ("records", "auto_correct", "auto_wrong", "review",
                                                          "review_truth_offered", "missed")}
        L.append(f"| {kind} | {n} | {c.get('auto_correct', 0)} | {c.get('auto_wrong', 0)} | "
                 f"{c.get('review', 0) + c.get('review_truth_offered', 0)} | {c.get('missed', 0)} | "
                 f"{', '.join(f'{k} {v}' for k, v in other.items()) or '—'} |")
    f, a, z = r["first_scan"], r["after_auto"], r["final"]
    L += ["\n## Re-scans\n",
          "| Stage | Open anomalies | Findings | Needing review |", "|---|---|---|---|",
          f"| First scan | {f['open_anomalies']} | {f['open_findings']} | {f['needs_review']} |",
          f"| After applying every automatic fix ({r['applied']['ok']}) | {a['open_anomalies']} | "
          f"{a['open_findings']} | {a['needs_review']} |",
          f"| After the reviews are settled | {z['open_anomalies']} | {z['open_findings']} | {z['needs_review']} |",
          f"\nA re-scan with nothing changed took {r['rescan_seconds_no_change']}s (cached resolutions); the first "
          f"scan took {r['first_scan_seconds']}s.\n"]
    if r["final_open"]:
        L.append("Still open after review:\n")
        for i in r["final_open"]:
            L.append(f"- {i['code']} {i['source']} {i['key']}: {i['explanation']}")
    with open(os.path.join(HERE, "models", "CLEANSING.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")


if __name__ == "__main__":
    main(sys.argv[1:])
