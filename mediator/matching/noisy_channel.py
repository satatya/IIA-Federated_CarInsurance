"""
A learned noisy channel: P(observed text | true plate).

The lecture's Needleman-Wunsch generalises edit distance with a substitution
matrix and gap costs. Here every cost is learned from data instead of chosen:
-log of how often the OCR (or a typist) actually makes that error. Training is
hard-EM -- align with the current costs, count, re-estimate, repeat.

Two channels ship with the mediator: `ocr`, learned from camera captures, and
`typing`, learned from mistyped plates, used to repair agency records.
"""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from typing import Dict, Iterable, List, Optional, Tuple

ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
_DEL = ""            # the "observed" symbol for a deleted true character


class NoisyChannel:
    def __init__(self, name: str = "ocr", alpha: float = 0.5):
        self.name = name
        self.alpha = alpha
        self.match_cost: Dict[str, float] = {}
        self.sub_cost: Dict[str, Dict[str, float]] = {}
        self.del_cost: Dict[str, float] = {}
        self.ins_cost: Dict[str, float] = {}
        self.swap_cost: float = 6.0
        self.trained_on = 0
        self._init_uniform()

    # ------------------------------------------------------------------
    def _init_uniform(self):
        for a in ALPHABET:
            self.match_cost[a] = 0.0
            self.del_cost[a] = 1.0
            self.ins_cost[a] = 1.0
            self.sub_cost[a] = {b: 1.0 for b in ALPHABET if b != a}
        self.swap_cost = 1.0

    def _sub(self, a: str, b: str) -> float:
        if a == b:
            return self.match_cost.get(a, 0.0)
        return self.sub_cost.get(a, {}).get(b, 9.0)

    # ------------------------------------------------------------------
    def _dp(self, obs: str, truth: str, keep_path: bool = False):
        """Viterbi alignment of `truth` (rows) producing `obs` (columns)."""
        n, m = len(truth), len(obs)
        INF = float("inf")
        D = [[INF] * (m + 1) for _ in range(n + 1)]
        B = [[None] * (m + 1) for _ in range(n + 1)] if keep_path else None
        D[0][0] = 0.0
        ins, dele = self.ins_cost, self.del_cost
        for i in range(n + 1):
            Di = D[i]
            for j in range(m + 1):
                if i == 0 and j == 0:
                    continue
                best, op = INF, None
                if i > 0 and j > 0:
                    v = D[i - 1][j - 1] + self._sub(truth[i - 1], obs[j - 1])
                    if v < best:
                        best, op = v, "M" if truth[i - 1] == obs[j - 1] else "S"
                if i > 0:
                    v = D[i - 1][j] + dele.get(truth[i - 1], 9.0)
                    if v < best:
                        best, op = v, "D"
                if j > 0:
                    v = Di[j - 1] + ins.get(obs[j - 1], 9.0)
                    if v < best:
                        best, op = v, "I"
                if (i > 1 and j > 1 and truth[i - 1] == obs[j - 2]
                        and truth[i - 2] == obs[j - 1] and truth[i - 1] != truth[i - 2]):
                    v = D[i - 2][j - 2] + self.swap_cost
                    if v < best:
                        best, op = v, "T"
                Di[j] = best
                if keep_path:
                    B[i][j] = op
        return D, B

    def cost(self, observed: str, truth: str) -> float:
        """-log P(observed | truth) along the best alignment (nats)."""
        if not observed:
            return sum(self.del_cost.get(c, 9.0) for c in truth)
        D, _ = self._dp(observed, truth)
        return D[len(truth)][len(observed)]

    def align(self, observed: str, truth: str) -> List[Tuple[str, str, str]]:
        """Operations (op, true_char(s), observed_char(s)) in reading order."""
        D, B = self._dp(observed, truth, keep_path=True)
        i, j, ops = len(truth), len(observed), []
        while i > 0 or j > 0:
            op = B[i][j]
            if op in ("M", "S"):
                ops.append((op, truth[i - 1], observed[j - 1]))
                i, j = i - 1, j - 1
            elif op == "D":
                ops.append(("D", truth[i - 1], ""))
                i -= 1
            elif op == "I":
                ops.append(("I", "", observed[j - 1]))
                j -= 1
            else:
                ops.append(("T", truth[i - 2:i], observed[j - 2:j]))
                i, j = i - 2, j - 2
        return list(reversed(ops))

    def explain(self, observed: str, truth: str) -> List[str]:
        out = []
        for op, t, o in self.align(observed, truth):
            if op == "S":
                out.append(f"{t}->{o} (p={math.exp(-self._sub(t, o)):.3f})")
            elif op == "D":
                out.append(f"dropped '{t}' (p={math.exp(-self.del_cost.get(t, 9.0)):.3f})")
            elif op == "I":
                out.append(f"extra '{o}' (p={math.exp(-self.ins_cost.get(o, 9.0)):.3f})")
            elif op == "T":
                out.append(f"swapped '{t}'->'{o}' (p={math.exp(-self.swap_cost):.3f})")
        return out

    # ------------------------------------------------------------------
    def fit(self, pairs: Iterable[Tuple[str, str]], iterations: int = 3) -> "NoisyChannel":
        pairs = [(t, o) for t, o in pairs if t]
        self._init_uniform()
        for _ in range(iterations):
            emit = defaultdict(Counter)       # true char -> observed char / "" (deleted)
            inserted = Counter()
            swaps = slots = insert_events = 0
            for truth, obs in pairs:
                obs = obs or ""
                for op, t, o in self.align(obs, truth):
                    if op in ("M", "S"):
                        emit[t][o] += 1
                        slots += 1
                    elif op == "D":
                        emit[t][_DEL] += 1
                        slots += 1
                    elif op == "I":
                        inserted[o] += 1
                        insert_events += 1
                    else:
                        swaps += 1
                        slots += 2
            self._estimate(emit, inserted, insert_events, swaps, slots)
        self.trained_on = len(pairs)
        return self

    def _estimate(self, emit, inserted, insert_events, swaps, slots):
        a = self.alpha
        k = len(ALPHABET) + 1
        for t in ALPHABET:
            row = emit.get(t, Counter())
            total = sum(row.values())
            # identity gets a strong prior: unseen characters are read correctly
            denom = total + a * k + 10.0
            self.match_cost[t] = -math.log((row.get(t, 0) + a + 10.0) / denom)
            self.del_cost[t] = -math.log((row.get(_DEL, 0) + a) / denom)
            self.sub_cost[t] = {o: -math.log((row.get(o, 0) + a) / denom)
                                for o in ALPHABET if o != t}
        p_ins = (insert_events + a) / (slots + insert_events + 2 * a)
        tot_ins = sum(inserted.values())
        for o in ALPHABET:
            p_char = (inserted.get(o, 0) + a) / (tot_ins + a * len(ALPHABET))
            self.ins_cost[o] = -math.log(p_ins * p_char)
        self.swap_cost = -math.log((swaps + a) / (slots + 2 * a))

    # ------------------------------------------------------------------
    def top_confusions(self, n: int = 12) -> List[Dict]:
        rows = []
        for t, subs in self.sub_cost.items():
            for o, c in subs.items():
                rows.append({"true": t, "read_as": o, "p": math.exp(-c)})
            rows.append({"true": t, "read_as": "(dropped)", "p": math.exp(-self.del_cost[t])})
        rows.sort(key=lambda r: -r["p"])
        return [{**r, "p": round(r["p"], 4)} for r in rows[:n]]

    def to_json(self) -> Dict:
        return {"name": self.name, "alpha": self.alpha, "trained_on": self.trained_on,
                "match": self.match_cost, "sub": self.sub_cost, "del": self.del_cost,
                "ins": self.ins_cost, "swap": self.swap_cost}

    @classmethod
    def from_json(cls, data: Dict) -> "NoisyChannel":
        ch = cls(data.get("name", "ocr"), data.get("alpha", 0.5))
        ch.match_cost, ch.sub_cost = data["match"], data["sub"]
        ch.del_cost, ch.ins_cost = data["del"], data["ins"]
        ch.swap_cost, ch.trained_on = data["swap"], data.get("trained_on", 0)
        return ch

    def save(self, path: str):
        with open(path, "w") as fh:
            json.dump(self.to_json(), fh)

    @classmethod
    def load(cls, path: str) -> "NoisyChannel":
        with open(path) as fh:
            return cls.from_json(json.load(fh))


class MixtureChannel:
    """
    P(observed | truth) when the noise process is unknown: a weighted mixture
    of channels. A plate typed into the search box may carry OCR-like errors
    (copied from a camera) or keyboard errors, so typed input is scored under
    both, and the explanation comes from whichever explains it better.
    """

    def __init__(self, channels, weights=None):
        self.channels = list(channels)
        self.weights = list(weights or [1.0 / len(self.channels)] * len(self.channels))
        self.name = "+".join(c.name for c in self.channels)
        self.trained_on = sum(c.trained_on for c in self.channels)

    def cost(self, observed: str, truth: str) -> float:
        terms = [math.log(w) - ch.cost(observed, truth) for ch, w in zip(self.channels, self.weights)]
        m = max(terms)
        return -(m + math.log(sum(math.exp(t - m) for t in terms)))

    def _best(self, observed, truth):
        return min(self.channels, key=lambda ch: ch.cost(observed, truth))

    def align(self, observed: str, truth: str):
        return self._best(observed, truth).align(observed, truth)

    def explain(self, observed: str, truth: str):
        ch = self._best(observed, truth)
        return [f"{op} [{ch.name}]" for op in ch.explain(observed, truth)]
