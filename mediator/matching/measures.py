"""
String similarity measures, as the Week 6-8 lecture defines them.

Each function returns a similarity in [0, 1] unless its name says distance.
`rapidfuzz` is used as a fast path where it computes exactly the same thing;
`python -m matching.measures` re-runs the lecture's worked examples.
"""
from __future__ import annotations

import math
from collections import Counter
from difflib import SequenceMatcher
from typing import Callable, Dict, Iterable, List, Optional, Sequence

try:                                             # optional fast path
    from rapidfuzz.distance import Levenshtein as _RFLev, OSA as _RFOSA
except Exception:                                # noqa: BLE001
    _RFLev = _RFOSA = None
# No fast path for Jaro / Jaro-Winkler: rapidfuzz and jellyfish floor the
# transposition term (t // 2), while the lecture's formula uses t / 2 exactly.
# They disagree whenever an odd number of common characters are out of order
# (7P77DX0K vs L007P4ZLW64: 0.438 vs the lecture's 0.383).
_RFJaro = _RFJW = None


# ----------------------------------------------------------------------
# Edit distance family
# ----------------------------------------------------------------------

def levenshtein(x: str, y: str) -> int:
    """Insert, delete, substitute, each cost 1 (lecture slide 18)."""
    if _RFLev is not None:
        return _RFLev.distance(x, y)
    n, m = len(x), len(y)
    prev = list(range(m + 1))
    for i in range(1, n + 1):
        cur = [i] + [0] * m
        for j in range(1, m + 1):
            c = 0 if x[i - 1] == y[j - 1] else 1
            cur[j] = min(prev[j - 1] + c, prev[j] + 1, cur[j - 1] + 1)
        prev = cur
    return prev[m]


def osa(x: str, y: str) -> int:
    """Optimal string alignment: Levenshtein plus adjacent transposition, cost 1."""
    if _RFOSA is not None:
        return _RFOSA.distance(x, y)
    n, m = len(x), len(y)
    d = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        d[i][0] = i
    for j in range(m + 1):
        d[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            c = 0 if x[i - 1] == y[j - 1] else 1
            d[i][j] = min(d[i - 1][j - 1] + c, d[i - 1][j] + 1, d[i][j - 1] + 1)
            if i > 1 and j > 1 and x[i - 1] == y[j - 2] and x[i - 2] == y[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[n][m]


def ed_similarity(x: str, y: str) -> float:
    """s = 1 - d / max(|x|, |y|) (lecture slide 17)."""
    if not x and not y:
        return 1.0
    return 1.0 - levenshtein(x, y) / max(len(x), len(y))


def osa_similarity(x: str, y: str) -> float:
    if not x and not y:
        return 1.0
    return 1.0 - osa(x, y) / max(len(x), len(y))


# ----------------------------------------------------------------------
# Jaro and Jaro-Winkler
# ----------------------------------------------------------------------

def jaro(x: str, y: str) -> float:
    """(c/|x| + c/|y| + (c - t/2)/c) / 3, window floor(max/2) - 1."""
    if _RFJaro is not None:
        return _RFJaro.similarity(x, y)
    if not x or not y:
        return 1.0 if x == y else 0.0
    w = max(max(len(x), len(y)) // 2 - 1, 0)
    used = [False] * len(y)
    xc = []
    for i, ch in enumerate(x):
        for j in range(max(0, i - w), min(len(y), i + w + 1)):
            if not used[j] and y[j] == ch:
                used[j] = True
                xc.append(ch)
                break
    c = len(xc)
    if c == 0:
        return 0.0
    yc = [y[j] for j in range(len(y)) if used[j]]
    t = sum(1 for a, b in zip(xc, yc) if a != b)
    return (c / len(x) + c / len(y) + (c - t / 2) / c) / 3


def jaro_winkler(x: str, y: str, pw: float = 0.1, max_prefix: int = 4) -> float:
    """(1 - PL*PW) * jaro + PL*PW (lecture slide 22), PL capped at 4."""
    if _RFJW is not None and pw == 0.1 and max_prefix == 4:
        return _RFJW.similarity(x, y)
    pl = 0
    for a, b in zip(x, y):
        if a != b or pl == max_prefix:
            break
        pl += 1
    j = jaro(x, y)
    return (1 - pl * pw) * j + pl * pw


# ----------------------------------------------------------------------
# Set-based
# ----------------------------------------------------------------------

def qgrams(s: str, q: int = 2, pad: bool = True) -> List[str]:
    """q-grams with '#' padding at both ends (lecture slide 24)."""
    if pad:
        s = "#" * (q - 1) + s + "#" * (q - 1)
    return [s[i:i + q] for i in range(len(s) - q + 1)]


def overlap(a: Iterable, b: Iterable) -> int:
    return len(set(a) & set(b))


def jaccard(a: Iterable, b: Iterable) -> float:
    a, b = set(a), set(b)
    u = a | b
    return len(a & b) / len(u) if u else 1.0


def dice(a: Iterable, b: Iterable) -> float:
    a, b = set(a), set(b)
    return 2 * len(a & b) / (len(a) + len(b)) if (a or b) else 1.0


def qgram_jaccard(x: str, y: str, q: int = 2) -> float:
    return jaccard(qgrams(x, q), qgrams(y, q))


class TfIdf:
    """tf * ln(N/df) vectors and their cosine (lecture slides 28-31)."""

    def __init__(self, docs: Iterable[Sequence[str]]):
        docs = list(docs)
        self.n = max(len(docs), 1)
        self.df = Counter(t for d in docs for t in set(d))
        self.max_idf = math.log(self.n)

    def idf(self, token: str) -> float:
        df = self.df.get(token)
        return math.log(self.n / df) if df else self.max_idf

    def vector(self, doc: Sequence[str]) -> Dict[str, float]:
        tf = Counter(doc)
        return {t: c * self.idf(t) for t, c in tf.items()}

    @staticmethod
    def cosine(va: Dict[str, float], vb: Dict[str, float]) -> float:
        dot = sum(w * vb.get(t, 0.0) for t, w in va.items())
        na = math.sqrt(sum(w * w for w in va.values()))
        nb = math.sqrt(sum(w * w for w in vb.values()))
        return dot / (na * nb) if na and nb else 0.0

    def similarity(self, a: Sequence[str], b: Sequence[str]) -> float:
        return self.cosine(self.vector(a), self.vector(b))


# ----------------------------------------------------------------------
# Ratcliff-Obershelp and phonetic
# ----------------------------------------------------------------------

def ratcliff_obershelp(x: str, y: str) -> float:
    """2 * matched / (|x| + |y|), recursive longest common substring."""
    return SequenceMatcher(None, x, y, autojunk=False).ratio()


_SOUNDEX = {**dict.fromkeys("BFPV", "1"), **dict.fromkeys("CGJKQSXZ", "2"),
            **dict.fromkeys("DT", "3"), "L": "4", **dict.fromkeys("MN", "5"), "R": "6"}


def soundex(name: str, standard: bool = True) -> str:
    """
    Four-character Soundex code.

    standard=False follows the lecture slide exactly; standard=True also drops
    a second letter whose code equals the first letter's (Pfister -> P236).
    """
    s = "".join(ch for ch in str(name).upper() if ch.isalpha())
    if not s:
        return ""
    first = s[0]
    rest = [c for c in s[1:] if c not in "WH"]
    coded = [_SOUNDEX.get(c, c) for c in rest]
    if standard and coded and coded[0] == _SOUNDEX.get(first):
        coded = coded[1:]
    collapsed = []
    for c in coded:
        if not (collapsed and c.isdigit() and collapsed[-1] == c):
            collapsed.append(c)
    digits = "".join(c for c in collapsed if c.isdigit())
    return (first + digits + "000")[:4]


# ----------------------------------------------------------------------
# Hybrid token measures (named in the lecture, not taught)
# ----------------------------------------------------------------------

def _tokens(s: str) -> List[str]:
    return [t for t in "".join(ch if ch.isalnum() else " " for ch in str(s).upper()).split() if t]


def monge_elkan(a: str, b: str, inner: Callable[[str, str], float] = jaro_winkler,
                symmetric: bool = True) -> float:
    """Mean over tokens of a of the best inner similarity in b."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0

    def one_way(xs, ys):
        return sum(max(inner(x, y) for y in ys) for x in xs) / len(xs)

    if not symmetric:
        return one_way(ta, tb)
    return (one_way(ta, tb) + one_way(tb, ta)) / 2


def soft_tfidf(a: str, b: str, tfidf: Optional[TfIdf] = None,
               inner: Callable[[str, str], float] = jaro_winkler, theta: float = 0.9) -> float:
    """TF/IDF cosine where near-identical tokens count as shared."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    tfidf = tfidf or TfIdf([ta, tb])
    va, vb = tfidf.vector(ta), tfidf.vector(tb)
    na = math.sqrt(sum(w * w for w in va.values()))
    nb = math.sqrt(sum(w * w for w in vb.values()))
    if not na or not nb:
        return 0.0
    score = 0.0
    for t, w in va.items():
        best, best_tok = 0.0, None
        for u in vb:
            s = inner(t, u)
            if s > best:
                best, best_tok = s, u
        if best >= theta:
            score += (w / na) * (vb[best_tok] / nb) * best
    return min(score, 1.0)


# ----------------------------------------------------------------------
# Registry for the plate bake-off
# ----------------------------------------------------------------------

MEASURES: Dict[str, Callable[[str, str], float]] = {
    "Levenshtein": ed_similarity,
    "Damerau (OSA)": osa_similarity,
    "Jaro": jaro,
    "Jaro-Winkler": jaro_winkler,
    "Jaccard (2-grams)": qgram_jaccard,
    "Ratcliff-Obershelp": ratcliff_obershelp,
    "Soundex (equal code)": lambda a, b: float(soundex(a) == soundex(b)),
}


def _selftest():
    checks = [
        ("ED dva/dave", levenshtein("dva", "dave"), 2),
        ("ED David Smiths/Davidd Simth", levenshtein("David Smiths", "Davidd Simth"), 4),
        ("jaro jon/john", round(jaro("jon", "john"), 3), 0.917),
        ("jaro Vishwanathan/Vishvnahtan", round(jaro("Vishwanathan", "Vishvnahtan"), 3), 0.847),
        ("JW Vishwanathan/Vishvnahtan", round(jaro_winkler("Vishwanathan", "Vishvnahtan"), 3), 0.908),
        ("Jaccard dave/dav", jaccard(qgrams("dave"), qgrams("dav")), 0.5),
        ("RO MATHEMATICS/MATEMATICA", round(ratcliff_obershelp("MATHEMATICS", "MATEMATICA"), 3), 0.857),
        ("Soundex Banarjee", soundex("Banarjee", standard=False), "B562"),
        ("Soundex Benerji", soundex("Benerji", standard=False), "B562"),
        ("Soundex Pfister (slide)", soundex("Pfister", standard=False), "P123"),
        ("Soundex Pfister (standard)", soundex("Pfister"), "P236"),
    ]
    ok = True
    for name, got, want in checks:
        flag = "ok" if got == want else "FAIL"
        ok &= got == want
        print(f"  {flag:<4} {name:<36} {got}")
    return ok


if __name__ == "__main__":
    raise SystemExit(0 if _selftest() else 1)
