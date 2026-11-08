"""
Export the vibe-coding record from git into vibe/manifest.json and vibe/CHANGES.md.

    python vibe/tools/export_manifest.py        (from the repository root)

For every prompt in vibe/prompts/ it collects:

- the prompt text;
- the generated(NN) commit: the code exactly as the assistant first wrote it,
  with a verbatim copy kept in vibe/generated/NN-*/;
- every reviewed(NN) commit: what the team changed after testing, why, and
  the diff.

The mediator's "Vibe coding" page reads the manifest. It also diffs each
generated snapshot against the current file live, so nothing is lost if the
repository is shipped without its .git folder.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VIBE = os.path.join(ROOT, "vibe")
TAG = re.compile(r"^(generated|reviewed)\((\d\d)\):\s*(.*)$")
MAX_DIFF_LINES = 400


def git(*args) -> str:
    return subprocess.run(["git", "-C", ROOT, *args], capture_output=True, text=True, check=True).stdout


def prompts():
    out = {}
    folder = os.path.join(VIBE, "prompts")
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".md"):
            continue
        with open(os.path.join(folder, name), encoding="utf-8") as fh:
            text = fh.read()
        num = name[:2]
        title = text.splitlines()[0].lstrip("# ").strip() if text else name
        out.setdefault(num, []).append({"file": f"vibe/prompts/{name}", "title": title, "text": text})
    return out


def commits():
    raw = git("log", "--reverse", "--format=%H%x1f%h%x1f%ad%x1f%s%x1f%b%x1e", "--date=iso")
    out = []
    for rec in raw.split("\x1e"):
        rec = rec.strip("\n")
        if not rec:
            continue
        full, short, date, subject, body = (rec.split("\x1f") + [""] * 5)[:5]
        m = TAG.match(subject)
        if not m:
            out.append({"kind": "other", "hash": short, "date": date, "subject": subject, "body": body.strip()})
            continue
        kind, num, summary = m.groups()
        files = [f for f in git("show", "--name-only", "--format=", full).splitlines() if f.strip()]
        entry = {"kind": kind, "step": num, "hash": short, "date": date, "subject": subject,
                 "summary": summary, "body": body.strip(), "files": files}
        if kind == "reviewed":
            diff = git("show", "--format=", "--unified=3", full, "--", *[f for f in files
                                                                       if not f.startswith("vibe/generated/")])
            lines = diff.splitlines()
            entry["diff"] = "\n".join(lines[:MAX_DIFF_LINES])
            entry["diff_truncated"] = len(lines) > MAX_DIFF_LINES
            entry["added"] = sum(1 for l in lines if l.startswith("+") and not l.startswith("+++"))
            entry["removed"] = sum(1 for l in lines if l.startswith("-") and not l.startswith("---"))
        out.append(entry)
    return out


def snapshots():
    out = {}
    gen = os.path.join(VIBE, "generated")
    if not os.path.isdir(gen):
        return out
    for step in sorted(os.listdir(gen)):
        files = []
        for dirpath, _, names in os.walk(os.path.join(gen, step)):
            for n in names:
                p = os.path.join(dirpath, n)
                files.append(os.path.relpath(p, os.path.join(gen, step)).replace(os.sep, "/"))
        out[step[:2]] = {"folder": f"vibe/generated/{step}", "files": sorted(files)}
    return out


def _items(paragraph: str):
    """A commit-message paragraph as lines for a quote: one per bullet, or the paragraph joined."""
    lines = [x for x in paragraph.splitlines() if not x.startswith(("Co-Authored-By", "Claude-Session"))]
    if not lines:
        return []
    if not lines[0].lstrip().startswith("- "):
        text = " ".join(x.strip() for x in lines)
        if not any(x.lstrip().startswith("- ") for x in lines[1:]):
            return [text] if text else []
    out = []
    for x in lines:
        if x.lstrip().startswith("- ") or not out:
            out.append(x.strip())
        else:
            out[-1] += " " + x.strip()
    return out


def main():
    ps, cs, snaps = prompts(), commits(), snapshots()
    steps = []
    for num in sorted(set(ps) | set(snaps) | {c["step"] for c in cs if c.get("step")}):
        steps.append({
            "step": num,
            "prompts": ps.get(num, []),
            "generated": [c for c in cs if c.get("step") == num and c["kind"] == "generated"],
            "reviewed": [c for c in cs if c.get("step") == num and c["kind"] == "reviewed"],
            "snapshot": snaps.get(num),
        })
    manifest = {"steps": steps, "other_commits": [c for c in cs if c["kind"] == "other"],
                "counts": {"generated": sum(1 for c in cs if c["kind"] == "generated"),
                           "reviewed": sum(1 for c in cs if c["kind"] == "reviewed")}}
    with open(os.path.join(VIBE, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=1)

    L = ["# What we changed in the generated code\n",
         "Every step below was generated from the prompt in `vibe/prompts/`, committed unchanged as "
         "`generated(NN)` (a verbatim copy is in `vibe/generated/`), then tested. Each fix the team made "
         "afterwards is a separate `reviewed(NN)` commit whose message says what testing showed and why the "
         "code changed. `git log --oneline` shows the sequence; `git diff <generated> <reviewed>` shows any change.\n"]
    order = {c["hash"]: i for i, c in enumerate(cs)}
    for s in steps:
        title = s["prompts"][0]["title"] if s["prompts"] else f"Step {s['step']}"
        L.append(f"## {title}\n")
        for g in s["generated"]:
            L.append(f"- **generated** `{g['hash']}`: {g['summary']} ({len(g['files'])} files)")
        for r in s["reviewed"]:
            L.append(f"- **reviewed** `{r['hash']}`: {r['summary']} (+{r.get('added', 0)}/-{r.get('removed', 0)} lines)")
            if r["body"]:
                for para in r["body"].split("\n\n"):
                    for item in _items(para):
                        L.append(f"  > {item}")
        # a later review filed under another step may still have changed this step's files
        later = []
        for g in s["generated"]:
            mine = {f for f in g["files"] if not f.startswith("vibe/")}
            for c in cs:
                if (c["kind"] == "reviewed" and c["step"] != s["step"] and order[c["hash"]] > order[g["hash"]]
                        and mine & set(c["files"]) and c not in later):
                    later.append(c)
        for c in later:
            touched = sorted({f.rsplit("/", 1)[-1] for g in s["generated"] for f in g["files"]} &
                             {f.rsplit("/", 1)[-1] for f in c["files"]})
            L.append(f"- also changed by **reviewed({c['step']})** `{c['hash']}`: {', '.join(touched)}")
        if not s["reviewed"] and not later and s["generated"]:
            L.append("- no changes were needed after testing")
        L.append("")
    with open(os.path.join(VIBE, "CHANGES.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L))
    print(f"wrote vibe/manifest.json ({len(steps)} steps, {manifest['counts']['generated']} generated and "
          f"{manifest['counts']['reviewed']} reviewed commits) and vibe/CHANGES.md")


if __name__ == "__main__":
    sys.exit(main())
