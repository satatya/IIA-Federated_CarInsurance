"""
Ripple Down Rules (Week 8), and the tokeniser and dictionaries they work on.

An RDR tree is a binary tree of rules. Each rule has a condition, a
conclusion, an EXCEPT child (tried when the rule fires) and an ELSE child
(tried when it does not). Classifying a case walks from the root: the last
rule that fired gives the conclusion, and the path taken is the trace that
tells an expert which rule to refine. When a case comes out wrong, the expert
adds one rule where the walk ended -- an exception under the rule that fired
wrongly, or an alternative after the last rule that failed -- and stores the
case that prompted it (the cornerstone case). Nothing already correct can
break, because the new rule only sees cases that reach that exact spot.

Conditions are data, not code -- lists of [feature, operator, value] tests --
so rules can be listed, traced, saved to JSON and added from the UI.

The pipeline is the lecture's: tokenise -> longest-phrase dictionary lookup
-> candidate tags -> pattern symbols (^ + B T A C S P ...) -> RDR labels ->
standardised, typed values. Four trees use it:

    ADDRESS   label each token of a composite address (house, block, building,
              landmark, street, area, city, state, PIN)
    VEHICLE   colour / make / model / trim in a free-text vehicle description
    FIR_REF   an insurer's "police report no." -> FIR/yyyy/nnnn
    QUESTION  tag the words of a natural-language question (nlq.py builds the
              structured query from the tags)
"""
from __future__ import annotations

import copy
import itertools
import json
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import catalog                                        # noqa: E402
from matching import plate_text                       # noqa: E402

from . import lexicon as L                             # noqa: E402

RULES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rules")


# ======================================================================
# Dictionaries
# ======================================================================
def _variants(phrase: str) -> List[str]:
    """Spellings a clerk might use for a phrase: abbreviations, roman numerals, dropped suffix."""
    words = phrase.split()
    options = []
    for w in words:
        opts = {w}
        for std, abbrs in L.ABBREVIATIONS:
            if w.lower() == std.lower():
                opts.update(a.rstrip(".") for a in abbrs)
        if w in L.ROMAN:
            opts.add(L.ROMAN[w])
        options.append(sorted(opts))
    out = {" ".join(words)}
    for combo in itertools.islice(itertools.product(*options), 64):
        out.add(" ".join(combo))
    if len(words) > 2 and (words[-1] in L.ROMAN or words[-1].isdigit()):
        out.add(" ".join(words[:-1]))                       # "Lajpat Nagar" for "Lajpat Nagar II"
    return sorted(out)


def _norm_phrase(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


class Lexicon:
    """Phrase -> {dictionary name: canonical value}. Built once from lexicon.py and catalog.py."""

    def __init__(self):
        self.phrases: Dict[str, Dict[str, str]] = {}
        self.max_len = 1
        add = self.add
        for city, locs in L.LOCALITIES.items():
            for loc in locs:
                for v in _variants(loc[0]):
                    add("AREA", v, f"{loc[0]}|{city}")
                for lm in loc[3]:
                    add("LANDMARK", lm, lm)
                for road in loc[4]:
                    add("ROAD", road, road)
        for city in L.CITY_STATE:
            add("CITY", city, city)
            for a in L.CITY_ALIASES.get(city, ()):
                add("CITY", a, city)
        add("CITY", "Delhi", "New Delhi")
        for code, name in L.STATES.items():
            if code != "BH":
                add("STATE", name, name)
        for g, meta in L.GANTRY_META.items():
            add("GANTRY", g, g)
            for short in self._gantry_short(g, meta):
                add("GANTRY", short, g)
        for w in ("H.No", "H No", "HNo", "House No", "House", "#"):
            add("HOUSE_MARK", w, "House No")
        for w in ("Flat", "Flt", "Flat No", "F.No", "Plot", "Plt", "Plot No"):
            add("FLAT_MARK", w, "Flat")
        for w in ("Block", "Blk", "Bl", "Tower", "Twr"):
            add("BLOCK_MARK", w, "Block")
        for w in ("Apartments", "Apts", "Apt", "Aptt", "Society", "Soc", "Residency", "Enclave", "Encl",
                  "Towers", "Heights", "Kunj", "Complex", "Residence", "Villa", "Valley"):
            add("BUILDING_TYPE", w, w)
        for w in ("Road", "Rd", "Marg", "Mg", "Street", "St", "Lane", "Highway", "Expressway", "Avenue",
                  "Main", "Cross", "Path", "Flyway", "Bypass", "Circle"):
            add("STREET_TYPE", w, w)
        for w in ("Nagar", "Ngr", "Vihar", "Colony", "Col", "Sector", "Sec", "Sect", "Phase", "Ph", "Phs",
                  "Layout", "Lyt", "Puram", "Garden", "Bagh", "Park", "Extension", "Extn"):
            add("AREA_TYPE", w, w)
        for w in ("near", "nr", "opp", "opposite", "behind", "bhd", "next to", "beside"):
            add("LANDMARK_MARK", w, "near")
        for w in ("R/o", "Ro", "S/O", "D/O", "W/O", "S/o", "D/o", "W/o", "C/O", "c/o", "Mob", "Address"):
            add("NOISE_MARK", w, w)
        # vehicles
        for make, aliases in catalog.MAKE_ALIASES.items():
            add("MAKE", make, make)
            for a in aliases:
                if len(a) > 2:
                    add("MAKE", a, make)
        for alias, model in L.MODEL_ALIASES.items():
            add("MODEL", alias, model)
        for m in catalog.MODELS:
            add("MODEL", m[1], m[1])
            for trim in m[3]:
                add("TRIM", trim, trim)
        for fam, paints in catalog.COLOURS.items():
            add("COLOUR", fam, fam)
            for p in paints:
                add("COLOUR", p, fam)
        for w, fam in {"gray": "GREY", "maroon": "RED", "beige": "BROWN", "golden": "BROWN", "gold": "BROWN",
                       "navy": "BLUE", "charcoal": "GREY", "safed": "WHITE", "kaala": "BLACK"}.items():
            add("COLOUR", w, fam)
        for w, body in L.BODY_WORDS.items():
            add("BODY", w, body or "*")
        # question words
        for intent, words in L.INTENT_WORDS.items():
            for w in words:
                add("INTENT", w, intent)
        for status, words in L.STATUS_WORDS.items():
            for w in words:
                add("STATUS", w, status)
        for m, i in L.MONTHS.items():
            add("MONTH", m, str(i))
        for w in ("today", "yesterday", "last", "past", "previous", "since", "after", "before", "between",
                  "during", "this", "week", "weeks", "month", "months", "year", "years", "day", "days", "ago",
                  "till", "until", "from", "to"):
            add("RELTIME", w, w)
        for w in ("owner", "owned by", "owned", "named", "name", "by", "of", "for", "about", "person",
                  "belonging to", "belongs to", "mr", "mrs", "ms", "shri", "smt"):
            add("NAME_CUE", w, w)
        for w in ("show", "me", "all", "the", "a", "an", "any", "find", "list", "give", "tell", "what", "which",
                  "who", "whose", "is", "are", "was", "were", "has", "have", "had", "did", "does", "do", "and",
                  "or", "with", "in", "on", "at", "it", "its", "their", "any", "everything", "details", "info",
                  "information", "history", "please", "get", "there", "that", "this", "these", "those", "how",
                  "many", "number", "plate", "registration", "regn", "no", "vehicle", "vehicles", "being", "been",
                  "got", "get", "issued", "against", "into", "also", "still", "not", "ever", "when"):
            add("STOP", w, w)

    @staticmethod
    def _gantry_short(name, meta):
        out = {meta[1]}
        low = name.lower()
        if "toll" in low:
            out |= {f"{meta[2]} toll", f"{meta[2]} toll plaza", "toll plaza"}
        if "lajpat" in low:
            out |= {"Lajpat Nagar gantry", "Ring Road gantry"}
        if "mayapuri" in low:
            out |= {"Mayapuri gantry"}
        if "ghaziabad" in low:
            out |= {"Ghaziabad border"}
        if "dnd" in low:
            out |= {"DND", "DND flyway"}
        if "airport" in low:
            out |= {"Airport Express", "T3", "airport"}
        if "yamuna" in low:
            out |= {"Yamuna Expressway"}
        if "sector 62" in low:
            out |= {"Sector 62 junction"}
        if "weh" in low:
            out |= {"WEH", "WEH Andheri", "Western Express Highway"}
        if "electronic city" in low:
            out |= {"Electronic City toll", "Electronic City flyover"}
        if "ajmer" in low:
            out |= {"Ajmer Road"}
        return out

    def add(self, dname: str, phrase: str, canonical: str):
        key = _norm_phrase(phrase)
        if not key:
            return
        self.phrases.setdefault(key, {})
        self.phrases[key].setdefault(dname, canonical)
        self.max_len = max(self.max_len, len(key.split()))

    def lookup(self, words: List[str]) -> Dict[str, str]:
        return self.phrases.get(" ".join(words), {})


LEX = Lexicon()


# ======================================================================
# Tokeniser
# ======================================================================
@dataclass
class Token:
    text: str
    low: str
    kind: str = "WORD"                 # WORD, PLATE, FIR, CHALLAN, CLAIM, POLICY, PHONE, DATE, MONEY, NUM, YEAR, PUNCT
    dicts: Dict[str, str] = field(default_factory=dict)
    start: int = 0
    end: int = 0
    tag: Optional[str] = None
    rule: Optional[str] = None
    trace: List[Tuple[str, bool]] = field(default_factory=list)
    value: Any = None

    @property
    def shape(self) -> str:
        t = self.text
        if t.isdigit():
            return "^"
        if re.fullmatch(r"[A-Za-z]+", t):
            return "Aa" if t[0].isupper() and not t.isupper() else ("AA" if t.isupper() else "a")
        if re.search(r"\d", t) and re.search(r"[A-Za-z]", t):
            return "X"
        return "P"

    def as_dict(self):
        return {"text": self.text, "kind": self.kind, "tag": self.tag, "rule": self.rule,
                "dicts": sorted(self.dicts), "value": self.value,
                "trace": [f"{r}{'+' if f else '-'}" for r, f in self.trace]}


SPECIAL = [
    ("PLATE", re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2}[\s\-\.]?\d{1,2}[\s\-\.]?[A-Za-z]{1,3}[\s\-\.]?\d{1,4}(?![A-Za-z0-9])")),
    ("PLATE", re.compile(r"(?<![A-Za-z0-9])\d{2}[\s\-]?BH[\s\-]?\d{4}[\s\-]?[A-Za-z]{1,2}(?![A-Za-z0-9])", re.I)),
    ("FIR", re.compile(r"\bFIR\s*/\s*\d{4}\s*/\s*\d{3,5}\b", re.I)),
    ("FIR", re.compile(r"\bFIR\b[\s\.:#-]*(?:No\.?|number)?[\s\.:#-]*\d{3,5}\s*(?:/|-|\s+dt\.?\s+)\s*(?:19|20)?\d{2}\b", re.I)),
    ("CHALLAN", re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{12}(?![0-9])")),
    ("CLAIM", re.compile(r"\bCLM-\d{7}\b", re.I)),
    ("POLICY", re.compile(r"\bPOL-\d{8}\b", re.I)),
    ("PHONE", re.compile(r"(?<!\d)(?:\+?91[\s\-]?|0)?[6-9]\d{4}[\s\-]?\d{5}(?!\d)")),
    ("DATE", re.compile(r"\b\d{1,2}[/\.-]\d{1,2}[/\.-](?:19|20)?\d{2}\b")),
    ("DATE", re.compile(r"\b(?:19|20)\d{2}-\d{2}-\d{2}\b")),
    ("MONEY", re.compile(r"(?:\b(?:Rs\.?|INR)|₹)\s?\d[\d,]*", re.I)),
]
# Order matters: a block-and-house ("B-604", "T2-503") and a letters-then-digits
# token ("i10", "XUV700", "T4") must be tried before plain words would split them.
WORD = re.compile(r"[A-Za-z]{1,2}\d?-\d+(?![A-Za-z])|[A-Za-z]+\d+[A-Za-z0-9]*|[A-Za-z]+(?:[/'][A-Za-z]+)?|"
                  r"\d+[A-Za-z][A-Za-z0-9]*|\d+(?:[/-][A-Za-z0-9]+)?|#|,")


def tokenize(text: str, lex: Lexicon = LEX, specials: bool = True) -> List[Token]:
    """Special spans first (plates, FIRs, numbers...), then words, then longest phrases."""
    spans: List[Tuple[int, int, str]] = []
    if specials:
        for kind, pat in SPECIAL:
            for m in pat.finditer(text):
                if any(not (m.end() <= s or m.start() >= e) for s, e, _ in spans):
                    continue
                if kind == "PLATE":
                    key = plate_text.normalise(m.group(0))
                    if not key or key[:2].upper() not in L.STATES and "BH" not in key:
                        continue
                spans.append((m.start(), m.end(), kind))
    spans.sort()
    raw: List[Token] = []
    pos = 0
    for s, e, kind in spans + [(len(text), len(text), None)]:
        for m in WORD.finditer(text, pos, s):
            t = m.group(0)
            kind_w = "YEAR" if re.fullmatch(r"(?:19|20)\d{2}", t) else ("NUM" if t.isdigit() else
                                                                        ("PUNCT" if t == "," else "WORD"))
            raw.append(Token(t, t.lower(), kind_w, start=m.start(), end=m.end()))
        if kind:
            raw.append(Token(text[s:e], text[s:e].lower(), kind, start=s, end=e))
        pos = e
    # longest-phrase lookup over runs of words ("New Delhi", "hit and run", "Lajpat Nagar II")
    out: List[Token] = []
    i = 0
    while i < len(raw):
        tok = raw[i]
        if tok.kind not in ("WORD", "NUM", "YEAR"):
            out.append(tok)
            i += 1
            continue
        best_j, best = i, {}
        for j in range(min(len(raw), i + lex.max_len), i, -1):
            run = raw[i:j]
            if any(t.kind not in ("WORD", "NUM", "YEAR") for t in run):
                continue
            words = [w for t in run for w in re.findall(r"[a-z0-9]+", t.low)]
            hit = lex.lookup(words)
            if hit and (j - i > 1 or True):
                best_j, best = j, hit
                break
        if best and best_j > i + 1:
            run = raw[i:best_j]
            merged = Token(text[run[0].start:run[-1].end], text[run[0].start:run[-1].end].lower(), "WORD",
                           dict(best), run[0].start, run[-1].end)
            out.append(merged)
            i = best_j
        else:
            tok.dicts = dict(lex.lookup(re.findall(r"[a-z0-9]+", tok.low)))
            if tok.text == "#":
                tok.dicts = {"HOUSE_MARK": "House No"}           # '#533': the number sign is a house marker
            out.append(tok)
            i += 1
    return out


# ======================================================================
# The rule engine
# ======================================================================
def _feature(tokens: List[Token], i: int, name: str):
    """Value of a feature for token i. Context features are prefixed prev./next./prev2."""
    offset = 0
    for prefix, d in (("prev2.", -2), ("prev.", -1), ("next.", 1), ("next2.", 2)):
        if name.startswith(prefix):
            offset, name = d, name[len(prefix):]
            break
    j = i + offset
    if j < 0 or j >= len(tokens):
        return None
    t = tokens[j]
    if name == "text":
        return t.text
    if name == "low":
        return t.low
    if name == "kind":
        return t.kind
    if name == "shape":
        return t.shape
    if name == "dicts":
        return set(t.dicts)
    if name == "tag":
        return t.tag
    if name == "len":
        return len(t.text)
    if name == "pos":
        return j
    if name == "last":
        return j == len(tokens) - 1
    if name == "first":
        return j == 0
    if name == "sentence":                         # the whole case, for global tests
        return " ".join(x.low for x in tokens)
    raise KeyError(f"unknown feature {name!r}")


def _test(tokens, i, test) -> bool:
    feat, op, val = test
    v = _feature(tokens, i, feat)
    if op == "has":
        return isinstance(v, set) and val in v
    if op == "hasany":
        return isinstance(v, set) and bool(v & set(val))
    if op == "nothas":
        return not (isinstance(v, set) and val in v)
    if op == "==":
        return v == val
    if op == "!=":
        return v != val
    if op == "in":
        return v in val
    if op == "notin":
        return v not in val
    if op == "re":
        return v is not None and re.search(val, str(v)) is not None
    if op == "notre":
        return v is None or re.search(val, str(v)) is None
    if op == "startswith":
        return v is not None and str(v).startswith(val)
    if op == "empty":
        return isinstance(v, set) and not v
    if op == "notempty":
        return isinstance(v, set) and bool(v)
    if op == "none":
        return v is None
    if op == "some":
        return v is not None
    if op == "<":
        return v is not None and v < val
    if op == ">":
        return v is not None and v > val
    raise KeyError(f"unknown operator {op!r}")


def describe_test(test) -> str:
    feat, op, val = test
    words = {"has": "has dictionary", "hasany": "has one of", "nothas": "lacks dictionary", "re": "matches",
             "notre": "does not match", "none": "is absent", "some": "is present", "empty": "is in no dictionary",
             "notempty": "is in some dictionary"}
    shown = "" if op in ("none", "some", "empty", "notempty") else json.dumps(sorted(val) if isinstance(val, set) else val)
    return f"{feat} {words.get(op, op)} {shown}".strip()


class RDRTree:
    """A single-classification RDR tree stored as nested dicts:
    {"id", "if": [[feature, op, value], ...], "then": conclusion, "because": cornerstone case,
     "except": {...} | None, "else": {...} | None}
    """

    def __init__(self, name: str, root: Dict, description: str = ""):
        self.name, self.root, self.description = name, root, description
        self._index()

    def _index(self):
        self.by_id: Dict[str, Dict] = {}

        def walk(n):
            if not n:
                return
            self.by_id[n["id"]] = n
            walk(n.get("except"))
            walk(n.get("else"))
        walk(self.root)

    def classify(self, tokens: List[Token], i: int):
        node, conclusion, fired_rule, trace = self.root, None, None, []
        while node:
            try:
                fired = all(_test(tokens, i, t) for t in node.get("if", []))
            except Exception:                                       # noqa: BLE001
                fired = False
            trace.append((node["id"], fired))
            if fired:
                conclusion, fired_rule = node["then"], node["id"]
                node = node.get("except")
            else:
                node = node.get("else")
        return conclusion, fired_rule, trace

    def label(self, tokens: List[Token]) -> List[Token]:
        """Label every token left to right, so later rules can see earlier tags."""
        for i, t in enumerate(tokens):
            t.tag, t.rule, t.trace = self.classify(tokens, i)
        return tokens

    def add_rule(self, at: str, branch: str, rule: Dict) -> Dict:
        """Attach a new rule as the EXCEPT or ELSE child of rule `at`, after any existing chain."""
        if at not in self.by_id:
            raise KeyError(f"no rule {at}")
        if branch not in ("except", "else"):
            raise ValueError("branch must be except or else")
        if rule["id"] in self.by_id:
            raise ValueError(f"rule id {rule['id']} exists")
        node = self.by_id[at]
        if node.get(branch) is None:
            node[branch] = rule
        else:                                      # walk the else-chain of that branch to its end
            cur = node[branch]
            while cur.get("else") is not None:
                cur = cur["else"]
            cur["else"] = rule
        self._index()
        return rule

    def next_id(self, prefix="R") -> str:
        n = 1 + max([int(re.sub(r"\D", "", k) or 0) for k in self.by_id] + [0])
        return f"{prefix}{n}"

    def as_dict(self):
        return {"name": self.name, "description": self.description, "root": self.root}

    def rules(self) -> List[Dict]:
        out = []

        def walk(n, depth, parent, branch):
            if not n:
                return
            out.append({"id": n["id"], "depth": depth, "parent": parent, "branch": branch,
                        "if": [describe_test(t) for t in n.get("if", [])] or ["true"],
                        "then": n["then"], "because": n.get("because")})
            walk(n.get("except"), depth + 1, n["id"], "except")
            walk(n.get("else"), depth, n["id"], "else")
        walk(self.root, 0, None, None)
        return out


def R(rid, tests, then, because=None, except_=None, else_=None):
    return {"id": rid, "if": tests, "then": then, "because": because, "except": except_, "else": else_}


# ======================================================================
# The rule trees
# ======================================================================
def _address_tree() -> Dict:
    return R("A0", [], "UNKNOWN", "default: nothing known about the token", except_=
      R("A00", [["kind", "==", "PUNCT"]], "PUNCT", "a comma ends a field", else_=
      R("A1", [["dicts", "has", "NOISE_MARK"]], "MARKER", "R/o H.No. 12 ... ('R/o' is a marker, not a field)", else_=
      R("A2", [["text", "re", r"^\d{6}$"]], "PIN", "... New Delhi - 110024", else_=
      R("A3", [["dicts", "has", "CITY"]], "CITY", "... Lajpat Nagar II, New Delhi ...", except_=
          R("A3a", [["prev.tag", "==", "CITY"]], "STATE", "New Delhi Delhi 110024: a city right after a city is the state",
            else_=R("A3c", [["prev.kind", "==", "PUNCT"], ["prev2.tag", "==", "CITY"]], "STATE",
                    "New Delhi, Delhi - 110024: the same, across a comma",
            else_=R("A3b", [["prev.dicts", "has", "LANDMARK_MARK"]], "LANDMARK", "near Gurgaon toll ... is a landmark"))),
      else_=
      R("A4", [["dicts", "has", "STATE"]], "STATE", "... Maharashtra - 400076", else_=
      R("A5", [["dicts", "has", "AREA"]], "AREA", "... Block C, Lajpat Nagar II, ...", except_=
          R("A5a", [["prev.dicts", "has", "LANDMARK_MARK"]], "LANDMARK",
            "near Lajpat Nagar Metro Station: an area name inside a landmark phrase",
            else_=R("A5b", [["next.dicts", "has", "BUILDING_TYPE"]], "BUILDING",
                    "Green Valley Society: 'Valley' style names before a building type")),
      else_=
      R("A6", [["dicts", "hasany", ["HOUSE_MARK", "FLAT_MARK"]]], "MARKER", "H.No. 123 / Flat 304", else_=
      R("A7", [["shape", "in", ["^", "X"]], ["prev.dicts", "hasany", ["HOUSE_MARK", "FLAT_MARK"]]], "HOUSE",
        "H.No. 123: the number after a house marker", else_=
      R("A8", [["text", "re", r"^\d+[/-][A-Za-z]{1,2}\d?$|^[A-Za-z]{1,2}\d?[/-]\d+$"]], "HOUSE_BLOCK",
        "617/F, B-604, T2-503, 305/T4: house and block (or tower) in one token", else_=
      R("A9", [["dicts", "has", "BLOCK_MARK"]], "MARKER", "Block C / C Blk", else_=
      R("A10", [["text", "re", r"^[A-Za-z]{1,2}\d?$"], ["prev.dicts", "has", "BLOCK_MARK"]], "BLOCK", "Block C",
        else_=
      R("A11", [["text", "re", r"^[A-Za-z]{1,2}\d?$"], ["next.dicts", "has", "BLOCK_MARK"]], "BLOCK", "C Block",
        except_=R("A11a", [["prev.dicts", "hasany", ["HOUSE_MARK", "FLAT_MARK"]]], "HOUSE",
                  "Flat C Tower: a letter after a flat marker is the flat"),
        else_=
      R("A12", [["dicts", "has", "LANDMARK_MARK"]], "MARKER", "near / opp. / behind", else_=
      R("A13", [["prev.tag", "in", ["LANDMARK"]], ["prev.dicts", "nothas", "CITY"]], "LANDMARK",
        "near Central Market: the landmark runs on", except_=
          R("A13a", [["dicts", "hasany", ["AREA", "CITY"]]], "AREA", "near X, Lajpat Nagar: an area ends the landmark"),
        else_=
      R("A14", [["prev.dicts", "has", "LANDMARK_MARK"]], "LANDMARK", "near Central Market", else_=
      R("A15", [["dicts", "has", "BUILDING_TYPE"]], "BUILDING", "Shanti Kunj Apartments", else_=
      R("A16", [["dicts", "hasany", ["STREET_TYPE", "ROAD"]]], "STREET", "Feroze Gandhi Road", except_=
          R("A16a", [["prev.tag", "==", "LANDMARK"]], "LANDMARK", "near Ring Road crossing: part of a landmark"),
        else_=
      R("A17", [["dicts", "has", "AREA_TYPE"]], "AREA", "Sector 62 / DLF Phase 2: area-type word", else_=
      R("A18", [["shape", "in", ["^", "X"]], ["pos", "==", 0]], "HOUSE", "123, C Blk ...: a leading number",
        else_=
      R("A19", [["shape", "==", "^"], ["prev.tag", "==", "AREA"]], "AREA", "Sector 62: the number of an area",
        )))))))))))))))))))))


def _vehicle_tree() -> Dict:
    return R("V0", [], "UNKNOWN", "default", except_=
      R("V1", [["dicts", "has", "MODEL"]], "MODEL", "Grey Maruti Suzuki Brezza ZXI", except_=
          R("V1a", [["low", "==", "city"], ["prev.low", "!=", "honda"], ["sentence", "notre", r"\bhonda\b"]],
            "UNKNOWN", "'city' alone is not the Honda City"), else_=
      R("V2", [["dicts", "has", "MAKE"]], "MAKE", "MARUTI SUZUKI", else_=
      R("V3", [["dicts", "has", "COLOUR"]], "COLOUR", "Grey ... / Starry Night Blue", else_=
      R("V4", [["dicts", "has", "TRIM"], ["prev.tag", "in", ["MODEL", "TRIM"]]], "TRIM", "Brezza ZXI", else_=
      R("V5", [["dicts", "has", "BODY"]], "BODY", "white car / bike"))))))


def _fir_tree() -> Dict:
    # The case here is the whole reference string as one token.
    return R("F0", [], "UNPARSED", "default", except_=
      R("F1", [["text", "re", r"FIR\s*/\s*(19|20)\d{2}\s*/\s*\d+"]], "CANONICAL", "FIR/2026/2813", else_=
      R("F2", [["text", "re", r"\d{3,5}\s*[/-]\s*(19|20)\d{2}\b"]], "NUM_YEAR", "FIR No. 4481/2025, PS Sarai Kale Khan",
        except_=R("F2a", [["text", "re", r"^\s*(19|20)\d{2}\s*[/-]\s*(19|20)\d{2}\s*$"]], "UNPARSED",
                  "2019/2024: two years, no case number"),
        else_=
      R("F2b", [["text", "re", r"\b(19|20)\d{2}\s*[/-]\s*\d{3,5}\b"]], "YEAR_NUM", "2025/4481: year first", else_=
      R("F3", [["text", "re", r"\d{3,5}\s*/\s*\d{2}\b"]], "NUM_YY", "FIR 1271/26: two-digit year", else_=
      R("F4", [["text", "re", r"\d{3,5}\s+dt\.?\s+(19|20)\d{2}"]], "NUM_DT_YEAR", "fir no 1271 dt 2026"))))))


def _question_tree() -> Dict:
    return R("Q0", [], "UNKNOWN", "default", except_=
      R("Q1", [["kind", "==", "PLATE"]], "PLATE", "everything about DL 01 S 4259", except_=
          R("Q1a", [["dicts", "has", "MODEL"]], "MODEL", "a model name that happens to fit the plate pattern"), else_=
      R("Q2", [["kind", "in", ["FIR", "CHALLAN", "CLAIM", "POLICY", "PHONE", "DATE", "MONEY"]]], "@kind",
        "FIR/2025/4481, CLM-0000097, a phone number, 12/03/2025", else_=
      R("Q3", [["dicts", "has", "INTENT"]], "INTENT", "stolen / accident / challan / claim / seen ...", except_=
          R("Q3a", [["low", "==", "found"], ["prev.low", "==", "not"]], "STOP", "'record not found' is not a recovery",
            else_=R("Q3b", [["low", "==", "fine"], ["prev.low", "in", ["is", "it's", "its", "all"]]], "STOP",
                    "'is it fine' is not a traffic fine",
            else_=R("Q3c", [["low", "==", "hit"], ["prev.low", "in", ["hotlist", "a"]], ["next.low", "!=", "and"]],
                    "INTENT:sighting", "a hotlist hit is a camera sighting, not an accident",
            else_=R("Q3d", [["low", "in", ["where", "movement", "movements"]], ["next.dicts", "has", "NAME_CUE"]],
                    "STOP", "'where does the owner live' is not about sightings")))), else_=
      R("Q4", [["dicts", "has", "STATUS"]], "STATUS", "pending / paid / settled ...", except_=
          R("Q4a", [["low", "==", "active"], ["next.dicts", "has", "INTENT"], ["next.low", "!=", "policy"]], "STOP",
            "'active' before a non-policy word"), else_=
      R("Q5", [["dicts", "has", "MODEL"]], "MODEL", "stolen Swift", except_=
          R("Q5a", [["low", "==", "city"], ["prev.low", "notin", ["honda", "white", "grey", "silver", "black", "red", "blue"]]],
            "STOP", "'which city' / 'in the city' is not the Honda City", else_=
          R("Q5b", [["low", "in", ["punch", "venue", "classic", "ace", "shine", "dost"]],
                    ["prev.dicts", "nothas", "MAKE"], ["prev.dicts", "nothas", "COLOUR"], ["next.dicts", "nothas", "BODY"]],
            "STOP", "ordinary words that are also model names need a make, colour or body nearby")), else_=
      R("Q6", [["dicts", "has", "MAKE"]], "MAKE", "Maruti / Hyundai", else_=
      R("Q7", [["dicts", "has", "COLOUR"]], "COLOUR", "white Brezza", else_=
      R("Q8", [["dicts", "has", "GANTRY"]], "GANTRY", "seen at NH-48 Gurugram toll", else_=
      R("Q9", [["dicts", "has", "AREA"]], "AREA", "stolen from Lajpat Nagar", except_=
          R("Q9a", [["prev.tag", "==", "NAME_CUE"], ["shape", "==", "Aa"], ["next.shape", "==", "Aa"]], "PERSON",
            "owner Model Town ...? a capitalised name after a name cue is a person"), else_=
      R("Q10", [["dicts", "has", "CITY"]], "CITY", "accidents in Gurugram", else_=
      R("Q11", [["dicts", "has", "MONTH"]], "MONTH", "in March 2025", except_=
          R("Q11a", [["low", "in", ["may", "mar", "jan", "dec", "sept"]], ["next.kind", "!=", "YEAR"],
                     ["prev.low", "notin", ["in", "since", "of", "during", "till", "until", "from", "before", "after"]]],
            "STOP", "'may' as a verb ('may be stolen') is not May"), else_=
      R("Q12", [["kind", "==", "YEAR"]], "YEAR", "in 2025", else_=
      R("Q13", [["dicts", "has", "RELTIME"]], "RELTIME", "last 30 days / since / after", except_=
          R("Q13a", [["low", "in", ["to", "from"]], ["next.kind", "notin", ["YEAR", "DATE", "NUM"]], ["next.dicts", "nothas", "MONTH"]],
            "STOP", "'to' and 'from' are time words only before a date"), else_=
      R("Q14", [["dicts", "has", "BODY"]], "BODY", "stolen bikes", else_=
      R("Q15", [["dicts", "has", "NAME_CUE"]], "NAME_CUE", "challans of Vihaan Chaudhry", else_=
      R("Q16", [["shape", "in", ["Aa", "AA", "a"]], ["prev.tag", "in", ["NAME_CUE", "PERSON"]], ["dicts", "empty", None]],
        "PERSON", "owned by Siddharth Prasad", except_=
          R("Q16a", [["shape", "==", "a"], ["prev.tag", "==", "PERSON"], ["len", "<", 3]], "STOP", "short lower-case words end a name"),
        else_=
      R("Q17", [["shape", "==", "Aa"], ["next.shape", "==", "Aa"], ["dicts", "empty", None], ["next.dicts", "empty", None]],
        "PERSON", "Siddharth Prasad's car: two capitalised unknown words", else_=
      R("Q18", [["dicts", "has", "STOP"]], "STOP", "show me / the / of", else_=
      R("Q19", [["kind", "==", "NUM"]], "NUM", "last 30 days"))))))))))))))))))))


TREES_BUILTIN = {
    "ADDRESS": (_address_tree, "Label each token of a composite address (Week 8 elementisation)."),
    "VEHICLE": (_vehicle_tree, "Colour, make, model and trim in a free-text vehicle description."),
    "FIR_REF": (_fir_tree, "Read an insurer's police-report reference as an FIR number."),
    "QUESTION": (_question_tree, "Tag the words of a natural-language question."),
}


class RuleBase:
    """The four trees, plus the rules an expert added through the UI (rules/added.json)."""

    def __init__(self, path: Optional[str] = None):
        self.path = path or os.path.join(RULES_DIR, "added.json")
        self.trees: Dict[str, RDRTree] = {}
        self.added: List[Dict] = []
        for name, (fn, desc) in TREES_BUILTIN.items():
            self.trees[name] = RDRTree(name, fn(), desc)
        self.load()

    def load(self):
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path) as fh:
                self.added = json.load(fh)
            for a in self.added:
                self.trees[a["tree"]].add_rule(a["at"], a["branch"], copy.deepcopy(a["rule"]))
        except Exception as exc:                                    # noqa: BLE001
            print(f"  RDR: could not load added rules ({exc}); using the built-in trees")

    def add(self, tree: str, at: str, branch: str, tests: List, then: str, because: str) -> Dict:
        t = self.trees[tree]
        rule = R(t.next_id(tree[0]), tests, then, because)
        # validate the tests before keeping the rule
        dummy = tokenize("test")
        for test in tests:
            _test(dummy, 0, test)
        t.add_rule(at, branch, copy.deepcopy(rule))
        self.added.append({"tree": tree, "at": at, "branch": branch, "rule": rule})
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w") as fh:
            json.dump(self.added, fh, indent=1, default=list)
        return rule


RULES = RuleBase()


# ======================================================================
# Elementisation and standardisation
# ======================================================================
SYMBOL = {"HOUSE": "^", "HOUSE_BLOCK": "^", "BLOCK": "K", "BUILDING": "B", "STREET": "T", "AREA": "A",
          "CITY": "C", "STATE": "S", "PIN": "P", "LANDMARK": "L", "MARKER": "", "UNKNOWN": "+"}


def address_pattern(tokens: List[Token]) -> str:
    """The lecture's pattern notation over the labels, e.g. ^K+AACSP."""
    return "".join(SYMBOL.get(t.tag, "+") for t in tokens if t.kind != "PUNCT")


def elementise_address(text: Optional[str], rules: RuleBase = None) -> Dict:
    """Composite address -> house, block, building, landmark, street, area, city, state, PIN."""
    rules = rules or RULES
    if not text:
        return {"fields": {}, "pattern": "", "tokens": [], "canonical": None}
    tokens = tokenize(text, specials=False)
    rules.trees["ADDRESS"].label(tokens)
    f: Dict[str, Any] = {}
    pending: List[str] = []
    for t in tokens:
        tag = t.tag
        if tag == "PUNCT":
            pending = []
            continue
        if tag == "UNKNOWN":
            pending.append(t.text)
            continue
        if tag in ("BUILDING", "STREET") and pending:
            f.setdefault(tag.lower(), " ".join(pending + [t.text]))
            pending = []
            continue
        if tag == "HOUSE_BLOCK":
            m = re.match(r"^(\d+)[/-]([A-Za-z]{1,2}\d?)$", t.text) or re.match(r"^([A-Za-z]{1,2}\d?)[/-](\d+)$", t.text)
            if m:
                a, b = m.groups()
                house, block = (a, b) if a.isdigit() else (b, a)
                f.setdefault("house", house)
                f.setdefault("block", block.upper())
        elif tag == "HOUSE":
            f.setdefault("house", re.sub(r"\D", "", t.text) or t.text)
        elif tag == "BLOCK":
            f.setdefault("block", t.text.upper())
        elif tag == "AREA":
            canon = t.dicts.get("AREA")
            if canon:
                area, city = canon.split("|")
                f.setdefault("area", area)
                f.setdefault("area_city", city)
            else:
                f["area_extra"] = (f.get("area_extra", "") + " " + t.text).strip()
        elif tag == "CITY":
            f.setdefault("city", t.dicts.get("CITY", t.text))
        elif tag == "STATE":
            f.setdefault("state", t.dicts.get("STATE") or t.dicts.get("CITY") or t.text)
        elif tag == "PIN":
            f.setdefault("pin", t.text)
        elif tag == "LANDMARK":
            f["landmark"] = (f.get("landmark", "") + " " + t.text).strip()
        elif tag in ("BUILDING", "STREET"):
            f.setdefault(tag.lower(), t.text)
        pending = [] if tag not in ("MARKER",) else pending
    if "city" not in f and "area_city" in f:
        f["city"] = f["area_city"]
    if f.get("city") == "New Delhi" and f.get("state") == "New Delhi":
        f["state"] = "Delhi"
    if "pin" not in f and f.get("area"):
        loc = L.locality_entry(f.get("area_city", f.get("city", "")), f["area"])
        if loc:
            f["pin_inferred"] = loc[1]          # from the locality, marked as inferred, never as read
    canon = ", ".join(x for x in [f.get("house") and f"House {f['house']}", f.get("block") and f"Block {f['block']}",
                                  f.get("area"), f.get("city"), f.get("pin") or f.get("pin_inferred")] if x)
    return {"fields": f, "pattern": address_pattern(tokens), "canonical": canon or None,
            "tokens": [t.as_dict() for t in tokens]}


def address_similarity(a: Dict, b: Dict) -> float:
    """Agreement of two elementised addresses on the fields that identify a house."""
    fa, fb = a.get("fields", a), b.get("fields", b)
    score, weight = 0.0, 0.0
    for key, w in (("pin", 2.0), ("area", 3.0), ("city", 1.0), ("house", 3.0), ("block", 1.0)):
        va = fa.get(key) or (fa.get("pin_inferred") if key == "pin" else None)
        vb = fb.get(key) or (fb.get("pin_inferred") if key == "pin" else None)
        if va and vb:
            weight += w
            score += w if str(va).lower() == str(vb).lower() else 0.0
    return round(score / weight, 3) if weight else 0.0


def standardise_vehicle(text: Optional[str], rules: RuleBase = None) -> Dict:
    rules = rules or RULES
    if not text:
        return {}
    tokens = tokenize(text, specials=False)
    rules.trees["VEHICLE"].label(tokens)
    out: Dict[str, Any] = {"models": []}
    for t in tokens:
        if t.tag == "MODEL" and t.dicts.get("MODEL") not in out["models"]:
            out["models"].append(t.dicts.get("MODEL"))
        if t.tag == "MODEL" and "model" not in out:
            out["model"] = t.dicts.get("MODEL")
        elif t.tag == "MAKE" and "make" not in out:
            out["make"] = t.dicts.get("MAKE")
        elif t.tag == "COLOUR" and "colour" not in out:
            out["colour"] = t.dicts.get("COLOUR")
        elif t.tag == "TRIM" and "trim" not in out:
            out["trim"] = t.text.upper()
        elif t.tag == "BODY" and "body" not in out and t.dicts.get("BODY") not in (None, "*"):
            out["body"] = t.dicts.get("BODY")
    if out.get("model") and not out.get("make"):
        entry = catalog.model_entry(out["model"])
        if entry:
            out["make"] = entry[0]
            out["make_inferred"] = True
    out["rules"] = [f"{t.text}:{t.tag}({t.rule})" for t in tokens if t.tag not in ("UNKNOWN", None)]
    return out


def standardise_fir_ref(text: Optional[str], rules: RuleBase = None) -> Dict:
    """An insurer's 'police report no.' -> {'fir': 'FIR/yyyy/nnnn', 'ps': ..., 'rule': ...}."""
    rules = rules or RULES
    if not text:
        return {}
    tok = Token(text, text.lower(), "REF")
    shape, rid, trace = rules.trees["FIR_REF"].classify([tok], 0)
    fir = None
    if shape == "CANONICAL":
        m = re.search(r"FIR\s*/\s*((?:19|20)\d{2})\s*/\s*(\d+)", text, re.I)
        fir = f"FIR/{m.group(1)}/{int(m.group(2))}"
    elif shape == "NUM_YEAR":
        m = re.search(r"(\d{3,5})\s*[/-]\s*((?:19|20)\d{2})\b", text)
        fir = f"FIR/{m.group(2)}/{int(m.group(1))}"
    elif shape == "YEAR_NUM":
        m = re.search(r"\b((?:19|20)\d{2})\s*[/-]\s*(\d{3,5})\b", text)
        fir = f"FIR/{m.group(1)}/{int(m.group(2))}"
    elif shape == "NUM_YY":
        m = re.search(r"(\d{3,5})\s*/\s*(\d{2})\b", text)
        fir = f"FIR/20{m.group(2)}/{int(m.group(1))}"
    elif shape == "NUM_DT_YEAR":
        m = re.search(r"(\d{3,5})\s+dt\.?\s+((?:19|20)\d{2})", text, re.I)
        fir = f"FIR/{m.group(2)}/{int(m.group(1))}"
    ps = None
    m = re.search(r"\bP\.?S\.?\s+([A-Za-z][A-Za-z0-9 ]+)", text)
    if m:
        ps = m.group(1).strip()
    return {"fir": fir, "ps": ps, "shape": shape, "rule": rid,
            "trace": [f"{r}{'+' if f else '-'}" for r, f in trace]}


def mine_patterns(addresses: List[str], n: int = 3, top: int = 12) -> Dict:
    """Sub-pattern mining over address patterns: the most frequent symbol n-grams."""
    full, subs = Counter(), Counter()
    for a in addresses:
        p = elementise_address(a)["pattern"]
        full[p] += 1
        for i in range(len(p) - n + 1):
            subs[p[i:i + n]] += 1
    return {"patterns": full.most_common(top), "subpatterns": subs.most_common(top)}
