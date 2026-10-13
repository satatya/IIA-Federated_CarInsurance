"""
A conditional logit over the candidate vehicles plus "none of these".

For one read with candidates v1..vn:

    U(v)    = w . f(v)            (how well vehicle v explains the read)
    U(none) = b . g(read)         (how likely no registered vehicle does)
    P       = softmax(U(v1) .. U(vn), U(none))

so the output is a probability for every approximately matching vehicle and
for abstaining, summing to one. Fitted by maximum likelihood, calibrated with
a temperature on held-out reads, and turned into decisions with bands chosen
by expected cost (lecture p72 and p81).
"""
from __future__ import annotations

import json
import math
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

BAND_AUTO, BAND_REVIEW, BAND_ABSTAIN = "AUTO", "REVIEW", "ABSTAIN"

# expected-cost weights used to choose the decision bands
COSTS = {"wrong_auto": 20.0, "review": 1.0, "missed": 3.0, "correct_auto": 0.0,
         "correct_abstain": 0.0}


class ConditionalLogit:
    def __init__(self, feature_names: Sequence[str], none_names: Sequence[str], l2: float = 0.05):
        self.feature_names = list(feature_names)
        self.none_names = list(none_names)
        self.l2 = l2
        self.w = np.zeros(len(self.feature_names))
        self.b = np.zeros(len(self.none_names))
        self.mu = np.zeros(len(self.feature_names))
        self.sd = np.ones(len(self.feature_names))
        self.gmu = np.zeros(len(self.none_names))
        self.gsd = np.ones(len(self.none_names))
        self.temperature = 1.0
        self.tau_high = 0.9
        self.tau_low = 0.5
        self.report: Dict = {}

    # ------------------------------------------------------------------
    def _std(self, F, G):
        return (F - self.mu) / self.sd, (G - self.gmu) / self.gsd

    def utilities(self, F: np.ndarray, g: np.ndarray) -> np.ndarray:
        """Utilities for the candidates followed by the none option."""
        Fs, gs = self._std(F, g)
        u = np.concatenate([Fs @ self.w if len(F) else np.zeros(0), [gs @ self.b]])
        return u / self.temperature

    def probabilities(self, F: np.ndarray, g: np.ndarray) -> np.ndarray:
        u = self.utilities(F, g)
        u = u - u.max()
        e = np.exp(u)
        return e / e.sum()

    # ------------------------------------------------------------------
    def fit(self, examples: List[Tuple[np.ndarray, np.ndarray, int]]):
        """
        examples: (F [n_cand x d], g [k], target) where target is the index of
        the true candidate, or n_cand for "none".
        """
        allF = np.vstack([F for F, _, _ in examples if len(F)])
        allG = np.vstack([g for _, g, _ in examples])
        self.mu, self.sd = allF.mean(0), allF.std(0) + 1e-6
        self.gmu, self.gsd = allG.mean(0), allG.std(0) + 1e-6
        # the constant column must survive standardisation
        const = np.isclose(allG.std(0), 0)
        self.gmu[const], self.gsd[const] = 0.0, 1.0
        data = [((F - self.mu) / self.sd, (g - self.gmu) / self.gsd, t) for F, g, t in examples]
        d, k = len(self.w), len(self.b)

        def loss_grad(theta):
            w, b = theta[:d], theta[d:]
            loss, gw, gb = 0.0, np.zeros(d), np.zeros(k)
            for F, g, t in data:
                u = np.concatenate([F @ w if len(F) else np.zeros(0), [g @ b]])
                u = u - u.max()
                p = np.exp(u)
                p /= p.sum()
                loss -= math.log(max(p[t], 1e-12))
                if len(F):
                    gw += F.T @ p[:-1]
                gb += p[-1] * g
                if t < len(F):
                    gw -= F[t]
                else:
                    gb -= g
            n = len(data)
            loss = loss / n + self.l2 * (w @ w + b @ b)
            return loss, np.concatenate([gw / n + 2 * self.l2 * w, gb / n + 2 * self.l2 * b])

        theta0 = np.zeros(d + k)
        try:
            from scipy.optimize import minimize
            res = minimize(loss_grad, theta0, jac=True, method="L-BFGS-B", options={"maxiter": 400})
            theta = res.x
        except ImportError:
            theta = theta0
            for _ in range(600):
                _, gr = loss_grad(theta)
                theta -= 0.5 * gr
        self.w, self.b = theta[:d], theta[d:]
        return self

    def fit_temperature(self, examples):
        best_t, best_nll = 1.0, float("inf")
        for t in np.linspace(0.5, 3.0, 26):
            self.temperature = t
            nll = -sum(math.log(max(self.probabilities(F, g)[tgt], 1e-12)) for F, g, tgt in examples)
            if nll < best_nll:
                best_t, best_nll = t, nll
        self.temperature = float(best_t)
        return self

    # ------------------------------------------------------------------
    @staticmethod
    def decide(p_top: float, tau_high: float, tau_low: float) -> str:
        if p_top >= tau_high:
            return BAND_AUTO
        if p_top >= tau_low:
            return BAND_REVIEW
        return BAND_ABSTAIN

    def choose_bands(self, outcomes: List[Tuple[float, bool, bool]]):
        """
        outcomes: (p_top, top_is_correct, truth_is_none) per validation read,
        where top is the most probable *vehicle* (never the none option).
        """
        best = None
        for th in np.linspace(0.50, 0.995, 100):
            for tl in np.linspace(0.20, th, 30):
                cost = 0.0
                for p, correct, none in outcomes:
                    band = self.decide(p, th, tl)
                    if band == BAND_AUTO:
                        cost += COSTS["correct_auto"] if correct else COSTS["wrong_auto"]
                    elif band == BAND_REVIEW:
                        cost += COSTS["review"]
                    else:
                        cost += COSTS["correct_abstain"] if none else COSTS["missed"]
                if best is None or cost < best[0]:
                    best = (cost, float(th), float(tl))
        self.tau_high, self.tau_low = round(best[1], 4), round(best[2], 4)
        return {"expected_cost_per_read": round(best[0] / max(len(outcomes), 1), 4),
                "tau_high": self.tau_high, "tau_low": self.tau_low}

    # ------------------------------------------------------------------
    def to_json(self) -> Dict:
        return {"feature_names": self.feature_names, "none_names": self.none_names,
                "w": self.w.tolist(), "b": self.b.tolist(), "mu": self.mu.tolist(),
                "sd": self.sd.tolist(), "gmu": self.gmu.tolist(), "gsd": self.gsd.tolist(),
                "temperature": self.temperature, "tau_high": self.tau_high,
                "tau_low": self.tau_low, "l2": self.l2, "report": self.report}

    @classmethod
    def from_json(cls, d: Dict) -> "ConditionalLogit":
        m = cls(d["feature_names"], d["none_names"], d.get("l2", 0.05))
        m.w, m.b = np.array(d["w"]), np.array(d["b"])
        m.mu, m.sd = np.array(d["mu"]), np.array(d["sd"])
        m.gmu, m.gsd = np.array(d["gmu"]), np.array(d["gsd"])
        m.temperature, m.tau_high, m.tau_low = d["temperature"], d["tau_high"], d["tau_low"]
        m.report = d.get("report", {})
        return m

    def save(self, path):
        with open(path, "w") as fh:
            json.dump(self.to_json(), fh, indent=1)

    @classmethod
    def load(cls, path):
        with open(path) as fh:
            return cls.from_json(json.load(fh))

    def weights_table(self) -> List[Dict]:
        rows = [{"feature": n, "weight": round(float(w), 4)} for n, w in zip(self.feature_names, self.w)]
        rows += [{"feature": f"none:{n}", "weight": round(float(b), 4)} for n, b in zip(self.none_names, self.b)]
        return rows
