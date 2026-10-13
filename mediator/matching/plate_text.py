"""
Plate text: normalisation, the national grammar, and grammar-driven repair.

Every noisy plate string in Part B passes through here first, whether it came
from an OCR pass over a camera image, an agency record in that agency's house
format, or a person typing at the roadside.

The grammar is the strongest piece of context we have for free. An Indian mark
is state (2 letters) + district (1-2 digits) + series (1-3 letters) + number
(4 digits). A digit sitting in the series, or a letter sitting in the number,
is impossible -- so if the OCR read `DL3CA8I234`, the 8 must have been a B and
the I must have been a 1. `repair()` finds exactly those corrections and
nothing else.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

# Indian state and union-territory registration codes.
STATE_CODES = frozenset("""
AN AP AR AS BR CG CH DD DL DN GA GJ HP HR JH JK KA KL LA LD MH ML MN MP MZ NL
OD OR PB PY RJ SK TN TR TS UK UP WB
""".split())

_GRAMMAR = re.compile(r"^([A-Z]{2})([0-9]{1,2})([A-Z]{1,3})([0-9]{4})$")
_NON_ALNUM = re.compile(r"[^A-Za-z0-9]")

# Glyphs an OCR engine confuses across the letter/digit boundary, with a cost
# for each substitution. Cheaper means the shapes are closer.
LETTER_TO_DIGIT = {
    "O": ("0", 0.2), "D": ("0", 0.5), "Q": ("0", 0.4), "I": ("1", 0.2),
    "L": ("1", 0.6), "T": ("7", 0.6), "Z": ("2", 0.3), "S": ("5", 0.3),
    "B": ("8", 0.3), "G": ("6", 0.4), "A": ("4", 0.5),
}
DIGIT_TO_LETTER = {
    "0": (("O", 0.2), ("D", 0.5), ("Q", 0.6)),
    "1": (("I", 0.2), ("L", 0.6), ("T", 0.8)),
    "2": (("Z", 0.3),),
    "4": (("A", 0.5),),
    "5": (("S", 0.3),),
    "6": (("G", 0.4),),
    "7": (("T", 0.6),),
    "8": (("B", 0.3),),
}


def normalise(raw) -> Optional[str]:
    """
    Canonical upper-case alphanumeric form of any raw plate string.

    >>> normalise(" dl-3c ab 1234 ")
    'DL3CAB1234'
    >>> normalise("IND DL 3C AB 1234")
    'DL3CAB1234'
    >>> normalise("INDORE")  # 'IND' is only a badge when a state code follows
    'INDORE'
    """
    if raw is None:
        return None
    text = _NON_ALNUM.sub("", str(raw)).upper()
    if not text:
        return None
    # Strip the badge only when what follows could itself be a whole plate:
    # "INDORE" starts with IND and "OR" is a real (old Odisha) code, but "ORE"
    # is not a plate.
    rest = text[3:]
    if text.startswith("IND") and 8 <= len(rest) <= 11 and rest[:2] in STATE_CODES:
        text = rest
    return text


def parse(mark: Optional[str]):
    """Split a canonical mark into (state, district, series, number), or None."""
    m = _GRAMMAR.match(mark or "")
    return m.groups() if m else None


def is_valid(mark: Optional[str]) -> bool:
    """Grammar holds and the state code is a real one."""
    parts = parse(mark)
    return bool(parts) and parts[0] in STATE_CODES


def format_as(mark: str, style: str) -> str:
    """
    Emit a canonical mark in an agency's house style.

    The grammar decides where the groups break: in DL3CAB1234 the district is
    "3" and the series is "CAB".

    >>> format_as("DL3CAB1234", "hyphenated")
    'DL-3-CAB-1234'
    >>> format_as("MH12AB1234", "spaced")
    'MH 12 AB 1234'
    >>> format_as("MH12AB1234", "compact")
    'MH12AB1234'
    """
    parts = parse(mark)
    if not parts or style == "compact":
        return mark
    return ("-" if style == "hyphenated" else " ").join(parts)


def pattern_class(raw) -> str:
    """
    How a raw value is written, independent of what it says.

    >>> pattern_class("DL-3C-AB-1234")
    'hyphenated'
    >>> pattern_class("dl 3c ab 1234")
    'spaced+lower'
    >>> pattern_class("  DL3CAB1234 ")
    'compact+padded'
    """
    if raw is None:
        return "missing"
    s = str(raw)
    mods = []
    if s != s.strip():
        mods.append("padded")
    core = s.strip()
    letters = [c for c in core if c.isalpha()]
    if letters and all(c.islower() for c in letters):
        mods.append("lower")
    elif letters and not all(c.isupper() for c in letters):
        mods.append("mixed")
    if "-" in core:
        base = "hyphenated"
    elif " " in core:
        base = "spaced"
    else:
        base = "compact"
    return "+".join([base] + mods)


# ----------------------------------------------------------------------
# Grammar-driven repair
# ----------------------------------------------------------------------

@dataclass(frozen=True)
class Repair:
    mark: str
    cost: float
    edits: Tuple[str, ...] = ()


def _slot_classes(length: int):
    """Every way to lay the four slots over a string of this length."""
    for d in (1, 2):
        for s in (1, 2, 3):
            if 2 + d + s + 4 == length:
                yield ["L"] * 2 + ["D"] * d + ["L"] * s + ["D"] * 4


def repair(mark: Optional[str], max_edits: int = 3) -> List[Repair]:
    """
    Grammar-valid readings reachable by fixing letter/digit confusions only.

    >>> [r.mark for r in repair("DL3CA8I234")]
    ['DL3CAB1234']
    >>> repair("DL3CAB1234")[0].cost   # already valid: zero-cost identity
    0.0
    """
    if not mark:
        return []
    out: Dict[str, Repair] = {}
    for classes in _slot_classes(len(mark)):
        options: List[List[Tuple[str, float, Optional[str]]]] = []
        feasible = True
        for i, (ch, want) in enumerate(zip(mark, classes)):
            is_letter = ch.isalpha()
            if (want == "L") == is_letter:
                options.append([(ch, 0.0, None)])
                continue
            if want == "D":
                sub = LETTER_TO_DIGIT.get(ch)
                choices = [(sub[0], sub[1], f"{ch}->{sub[0]}@{i}")] if sub else []
            else:
                choices = [(c, w, f"{ch}->{c}@{i}") for c, w in DIGIT_TO_LETTER.get(ch, ())]
            if not choices:
                feasible = False
                break
            options.append(choices)
        if not feasible:
            continue
        n_edits = sum(1 for o in options if o[0][2] is not None)
        if n_edits > max_edits:
            continue
        for combo in itertools.product(*options):
            cand = "".join(c for c, _, _ in combo)
            if not is_valid(cand):
                continue
            cost = round(sum(w for _, w, _ in combo), 3)
            edits = tuple(e for _, _, e in combo if e)
            prev = out.get(cand)
            if prev is None or cost < prev.cost:
                out[cand] = Repair(cand, cost, edits)
    return sorted(out.values(), key=lambda r: (r.cost, r.mark))


# ----------------------------------------------------------------------
# Hypotheses from several OCR passes
# ----------------------------------------------------------------------

@dataclass
class Hypothesis:
    mark: str
    weight: float
    valid: bool
    passes: List[str] = field(default_factory=list)
    repairs: List[str] = field(default_factory=list)

    def as_dict(self):
        return {"mark": self.mark, "weight": round(self.weight, 4), "valid": self.valid,
                "passes": self.passes, "repairs": self.repairs}


def hypotheses(readings: Iterable[Tuple[str, float]] | Iterable[Tuple[str, float, str]],
               repair_discount: float = 1.5, limit: int = 8) -> List[Hypothesis]:
    """
    Merge several OCR readings into ranked plate hypotheses.

    Each reading is (raw_text, weight) or (raw_text, weight, pass_name). A
    grammar-invalid reading also contributes its repairs, discounted by how
    many confusions each repair needed.
    """
    merged: Dict[str, Hypothesis] = {}

    def add(mark, weight, valid, pass_name, repairs=()):
        h = merged.get(mark)
        if h is None:
            h = merged[mark] = Hypothesis(mark, 0.0, valid)
        h.weight += weight
        if pass_name and pass_name not in h.passes:
            h.passes.append(pass_name)
        for r in repairs:
            if r not in h.repairs:
                h.repairs.append(r)

    for item in readings:
        raw, weight = item[0], float(item[1])
        pass_name = item[2] if len(item) > 2 else None
        mark = normalise(raw)
        if not mark or weight <= 0:
            continue
        if is_valid(mark):
            add(mark, weight, True, pass_name)
            continue
        add(mark, weight * 0.5, False, pass_name)
        for r in repair(mark):
            add(r.mark, weight / (1.0 + repair_discount * r.cost), True, pass_name, r.edits)

    ranked = sorted(merged.values(), key=lambda h: (-h.weight, not h.valid, h.mark))
    return ranked[:limit]
