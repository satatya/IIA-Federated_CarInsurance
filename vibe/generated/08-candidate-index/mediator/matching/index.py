"""
Candidate generation for noisy plates: the lecture's filter-and-verify.

A query is never compared with every registered plate. Four cheap channels
propose candidates, and only those reach the expensive scorer:

  exact      hash lookup on the canonical mark
  lookalike  same confusable key (O/0, I/1, S/5, B/8, Z/2, G/6, A/4 collapsed)
  qgram      bigram inverted index + count filter + size filter (ED <= k)
  tfidf      top-K by bigram TF-IDF cosine (rare bigrams carry identity)

`ppjoin` is the batch version: every read against every plate on Jaccard,
with prefix and position filtering.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import plate as plate_util
from .measures import qgrams


def _grams(s: str) -> Counter:
    return Counter(qgrams(s, 2, pad=True))


class PlateIndex:
    def __init__(self, marks: Iterable[str] = (), max_ed: int = 3, top_k: int = 20):
        self.max_ed = max_ed
        self.top_k = top_k
        self.marks: Set[str] = set()
        self.by_key: Dict[str, Set[str]] = defaultdict(set)
        self.postings: Dict[str, Dict[str, int]] = defaultdict(dict)   # gram -> {mark: count}
        self.grams: Dict[str, Counter] = {}
        self.df: Counter = Counter()
        for m in marks:
            self.add(m)

    # -- maintenance ------------------------------------------------------
    def add(self, mark: str):
        if not mark or mark in self.marks:
            return
        self.marks.add(mark)
        self.by_key[plate_util.confusable_key(mark)].add(mark)
        g = _grams(mark)
        self.grams[mark] = g
        for gram, c in g.items():
            self.postings[gram][mark] = c
            self.df[gram] += 1

    def remove(self, mark: str):
        if mark not in self.marks:
            return
        self.marks.discard(mark)
        key = plate_util.confusable_key(mark)
        self.by_key[key].discard(mark)
        for gram in self.grams.pop(mark, {}):
            self.postings[gram].pop(mark, None)
            self.df[gram] -= 1

    def __len__(self):
        return len(self.marks)

    # -- similarity helpers -----------------------------------------------
    def _idf(self, gram: str) -> float:
        n = max(len(self.marks), 1)
        df = self.df.get(gram, 0)
        return math.log(n / df) if df > 0 else math.log(n + 1)

    def _vec(self, g: Counter) -> Dict[str, float]:
        return {gram: c * self._idf(gram) for gram, c in g.items()}

    def cosine(self, query: str, mark: str) -> float:
        va, vb = self._vec(_grams(query)), self._vec(self.grams.get(mark) or _grams(mark))
        dot = sum(w * vb.get(t, 0.0) for t, w in va.items())
        na = math.sqrt(sum(w * w for w in va.values()))
        nb = math.sqrt(sum(w * w for w in vb.values()))
        return dot / (na * nb) if na and nb else 0.0

    def qgram_overlap(self, query: str, mark: str) -> int:
        a, b = _grams(query), self.grams.get(mark) or _grams(mark)
        return sum(min(c, b.get(g, 0)) for g, c in a.items())

    # -- candidate generation ---------------------------------------------
    def candidates(self, queries: Sequence[str] | str) -> Tuple[Dict[str, Set[str]], Dict]:
        if isinstance(queries, str):
            queries = [queries]
        out: Dict[str, Set[str]] = defaultdict(set)
        per_channel = Counter()
        for q in queries:
            if not q:
                continue
            if q in self.marks:
                out[q].add("exact")
            for m in self.by_key.get(plate_util.confusable_key(q), ()):
                out[m].add("lookalike")
            # count filter over the multiset bigram overlap
            qg = _grams(q)
            acc: Dict[str, int] = defaultdict(int)
            for gram, c in qg.items():
                for m, cm in self.postings.get(gram, {}).items():
                    acc[m] += min(c, cm)
            q_size = sum(qg.values())
            scores = []
            for m, ov in acc.items():
                if abs(len(m) - len(q)) > self.max_ed:
                    continue                                    # size filter
                need = max(q_size, len(m) + 1) - 2 * self.max_ed
                if ov >= need:
                    out[m].add("qgram")
                scores.append(m)
            # tfidf channel: rank the plates sharing at least one bigram
            va = self._vec(qg)
            na = math.sqrt(sum(w * w for w in va.values())) or 1.0
            ranked = []
            for m in scores:
                vb = self._vec(self.grams[m])
                nb = math.sqrt(sum(w * w for w in vb.values())) or 1.0
                ranked.append((sum(w * vb.get(t, 0.0) for t, w in va.items()) / (na * nb), m))
            ranked.sort(reverse=True)
            for _, m in ranked[: self.top_k]:
                out[m].add("tfidf")
        for chans in out.values():
            for c in chans:
                per_channel[c] += 1
        n = len(self.marks)
        stats = {"candidates": len(out), "registry": n, "per_channel": dict(per_channel),
                 "reduction_ratio": round(1 - len(out) / n, 4) if n else 0.0}
        return dict(out), stats


# ======================================================================
# PPJoin: prefix + position filtering for a batch Jaccard join
# ======================================================================

def ppjoin(R: Dict[str, str], S: Dict[str, str], t: float = 0.5):
    """
    All (r_id, s_id) with Jaccard(bigrams(r), bigrams(s)) >= t.

    R and S map ids to strings. Returns (matches, stats), matches being a list
    of (r_id, s_id, jaccard).
    """
    def toks(s):
        return sorted(set(qgrams(s, 2, pad=True)))

    rt = {k: toks(v) for k, v in R.items() if v}
    st = {k: toks(v) for k, v in S.items() if v}
    freq = Counter(tok for d in (rt, st) for ts in d.values() for tok in ts)
    order = {tok: (freq[tok], tok) for tok in freq}
    for d in (rt, st):
        for k in d:
            d[k].sort(key=lambda tok: order[tok])

    def prefix_len(n):
        return n - math.ceil(t * n) + 1

    index: Dict[str, List[Tuple[str, int]]] = defaultdict(list)
    for sid, ts in st.items():
        for j, tok in enumerate(ts[: prefix_len(len(ts))]):
            index[tok].append((sid, j))

    matches, probed, pruned, verified = [], 0, 0, 0
    for rid, rts in rt.items():
        A: Dict[str, int] = defaultdict(int)
        dead: Set[str] = set()
        for i, tok in enumerate(rts[: prefix_len(len(rts))]):
            for sid, j in index.get(tok, ()):
                if sid in dead:
                    continue
                probed += 1
                sts = st[sid]
                if len(sts) < t * len(rts) or len(rts) < t * len(sts):
                    dead.add(sid)                          # size filter
                    continue
                alpha = math.ceil(t / (1 + t) * (len(rts) + len(sts)))
                ubound = 1 + min(len(rts) - i - 1, len(sts) - j - 1)
                if A[sid] + ubound >= alpha:
                    A[sid] += 1
                else:
                    A[sid] = 0
                    dead.add(sid)                          # position filter
                    pruned += 1
        for sid, a in A.items():
            if sid in dead or a == 0:
                continue
            verified += 1
            sr, ss = set(rts), set(st[sid])
            j = len(sr & ss) / len(sr | ss)
            if j >= t:
                matches.append((rid, sid, round(j, 4)))
    stats = {"pairs_all": len(rt) * len(st), "probed": probed, "pruned_by_position": pruned,
             "verified": verified, "matches": len(matches),
             "reduction_ratio": round(1 - verified / max(len(rt) * len(st), 1), 6)}
    return matches, stats
