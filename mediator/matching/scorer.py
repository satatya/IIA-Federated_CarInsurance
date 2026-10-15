"""
A conditional logit over the candidate vehicles plus "none of these".

For one read with candidates v1..vn:

    U(v)    = w . f(v)            (how well vehicle v explains the read)
    U(none) = b . g(read)         (how likely no registered vehicle does)
    P       = softmax(U(v1) .. U(vn), U(none))

so the output is a probability for every approximately matching vehicle and
for abstaining, summing to one. Fitted by maximum likelihood, calibrated with
a temperature on held-out reads, and turned into decisions with bands chosen
by expected cost (lecture p72 and p81): auto-attribute when the best vehicle
is near certain, abstain when "none" is likely, otherwise review.
"""
from __future__ import annotations

import json
import math
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

BAND_AUTO, BAND_REVIEW, BAND_ABSTAIN = "AUTO", "REVIEW", "ABSTAIN"

# What each outcome costs, in units of one human review. A wrong automatic
# attribution (a fine or an alert sent to the wrong owner, or a camera record
# rewritten to the wrong plate) is the expensive one: fifty reviews' worth,
# which puts the Bayes auto threshold at 1 - 1/50 = 0.98, the auto-merge band
# of lecture p81. Missing a vehicle (abstaining on a registered one) costs three.
COSTS = {"wrong_auto": 50.0, "review": 1.0, "missed": 3.0}


def bayes_bands(costs=COSTS):
    """
    Thresholds that minimise expected cost if the probabilities were perfectly
    calibrated: auto when 20(1 - p_top) <= 1, abstain when 3(1 - p_none) <= 1.
    """
    return 1 - costs["review"] / costs["wrong_auto"], 1 - costs["review"] / costs["missed"]


def decide(p_top: float, p_none: float, tau_auto: float, tau_none: float) -> str:
    """AUTO if the best vehicle is near certain, ABSTAIN if no registered vehicle
    is the likely source, otherwise a person reviews the shortlist."""
    if p_top >= tau_auto:
        return BAND_AUTO
    if p_none >= tau_none:
        return BAND_ABSTAIN
    return BAND_REVIEW


def outcome_cost(band: str, correct: bool, none: bool, costs=COSTS) -> float:
    if band == BAND_AUTO:
        return 0.0 if (correct and not none) else costs["wrong_auto"]
    if band == BAND_REVIEW:
        return costs["review"]
    return 0.0 if none else costs["missed"]


def tune_bands(p_top, p_none, correct, none, costs=COSTS):
    """
    Grid search for (tau_auto, tau_none) minimising expected cost on held-out
    reads. Ties are broken towards the Bayes thresholds, so a flat validation
    curve does not push the auto band lower than the evidence supports.
    """
    pt, pn = np.asarray(p_top, float), np.asarray(p_none, float)
    ok = np.asarray(correct, bool) & ~np.asarray(none, bool)
    nn = np.asarray(none, bool)
    ta_grid = np.round(np.linspace(0.50, 0.999, 120), 4)
    tn_grid = np.round(np.linspace(0.30, 0.99, 70), 4)
    ba, bn = bayes_bands(costs)
    best = None
    for ta in ta_grid:
        auto = pt >= ta
        wrong_auto = float(np.sum(auto & ~ok)) * costs["wrong_auto"]
        rest = ~auto
        # vectorise over tau_none
        abst = rest[None, :] & (pn[None, :] >= tn_grid[:, None])
        rev = rest[None, :] & ~abst
        cost = wrong_auto + rev.sum(1) * costs["review"] + (abst & ~nn[None, :]).sum(1) * costs["missed"]
        for tn, c in zip(tn_grid, cost):
            key = (round(float(c), 6), abs(ta - ba) + abs(tn - bn))
            if best is None or key < best[0]:
                best = (key, float(ta), float(tn))
    n = max(len(pt), 1)
    return {"tau_auto": best[1], "tau_none": best[2], "expected_cost_per_read": round(best[0][0] / n, 4),
            "bayes_tau_auto": round(ba, 4), "bayes_tau_none": round(bn, 4)}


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
        self.tau_auto, self.tau_none = bayes_bands()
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
    @staticmethod
    def _pack(examples, mu, sd, gmu, gsd):
        """
        Pad every read's candidates into one array, so the likelihood of all
        reads is a few matrix products instead of a Python loop:
        X [reads x max candidates x d], a mask of real candidates, G [reads x k],
        and each target as a column index (the last column is "none").
        """
        n = len(examples)
        width = max([len(F) for F, _, _ in examples] + [0])
        d, k = len(mu), len(gmu)
        X = np.zeros((n, width, d))
        mask = np.zeros((n, width), bool)
        G = np.zeros((n, k))
        T = np.zeros(n, int)
        for r, (F, g, t) in enumerate(examples):
            m = len(F)
            if m:
                X[r, :m] = (F - mu) / sd
                mask[r, :m] = True
            G[r] = (g - gmu) / gsd
            T[r] = t if t < m else width
        return X, mask, G, T

    @staticmethod
    def _log_probs(X, mask, G, w, b, temperature=1.0):
        U = np.concatenate([np.where(mask, X @ w, -np.inf), (G @ b)[:, None]], axis=1) / temperature
        top = U.max(1, keepdims=True)
        return U - (top + np.log(np.exp(U - top).sum(1, keepdims=True)))

    def fit(self, examples: List[Tuple[np.ndarray, np.ndarray, int]]):
        """
        examples: (F [n_cand x d], g [k], target) where target is the index of
        the true candidate, or n_cand for "none". Maximum likelihood with an L2
        penalty on the standardised weights.
        """
        allF = np.vstack([F for F, _, _ in examples if len(F)])
        allG = np.vstack([g for _, g, _ in examples])
        self.mu, self.sd = allF.mean(0), allF.std(0) + 1e-6
        self.gmu, self.gsd = allG.mean(0), allG.std(0) + 1e-6
        # the constant column must survive standardisation
        const = np.isclose(allG.std(0), 0)
        self.gmu[const], self.gsd[const] = 0.0, 1.0
        X, mask, G, T = self._pack(examples, self.mu, self.sd, self.gmu, self.gsd)
        n, width, d = X.shape
        k = G.shape[1]
        rows = np.arange(n)
        is_none = T == width
        Xt = np.zeros((n, d))
        Xt[~is_none] = X[rows[~is_none], T[~is_none]]

        def loss_grad(theta):
            w, b = theta[:d], theta[d:]
            logp = self._log_probs(X, mask, G, w, b)
            p = np.exp(logp)
            loss = -logp[rows, T].mean() + self.l2 * (w @ w + b @ b)
            gw = (np.einsum("nc,ncd->d", p[:, :width], X) - Xt.sum(0)) / n
            gb = (p[:, width] @ G - G[is_none].sum(0)) / n
            return loss, np.concatenate([gw + 2 * self.l2 * w, gb + 2 * self.l2 * b])

        theta0 = np.zeros(d + k)
        try:
            from scipy.optimize import minimize
            res = minimize(loss_grad, theta0, jac=True, method="L-BFGS-B", options={"maxiter": 1000})
            theta = res.x
        except ImportError:
            theta = theta0
            for _ in range(2000):
                _, gr = loss_grad(theta)
                theta -= 0.5 * gr
        self.w, self.b = theta[:d], theta[d:]
        return self

    def nll(self, examples) -> float:
        """Mean negative log-likelihood of the true answers (a proper scoring rule)."""
        X, mask, G, T = self._pack(examples, self.mu, self.sd, self.gmu, self.gsd)
        logp = self._log_probs(X, mask, G, self.w, self.b, self.temperature)
        return float(-logp[np.arange(len(T)), T].mean())

    def fit_temperature(self, examples, min_t: float = 0.05):
        """One temperature for all utilities, chosen by likelihood on held-out reads."""
        X, mask, G, T = self._pack(examples, self.mu, self.sd, self.gmu, self.gsd)
        rows = np.arange(len(T))
        best_t, best_nll = 1.0, float("inf")
        for t in np.exp(np.linspace(np.log(0.05), np.log(4.0), 60)):
            if t < min_t:
                continue
            nll = float(-self._log_probs(X, mask, G, self.w, self.b, t)[rows, T].sum())
            if nll < best_nll:
                best_t, best_nll = t, nll
        self.temperature = float(best_t)
        return self

    # ------------------------------------------------------------------
    def choose_bands(self, outcomes: List[Tuple[float, float, bool, bool]]):
        """outcomes: (p_top, p_none, top_is_correct, truth_is_none) per held-out read."""
        if not outcomes:
            return {"tau_auto": self.tau_auto, "tau_none": self.tau_none}
        pt, pn, ok, nn = zip(*outcomes)
        res = tune_bands(pt, pn, ok, nn)
        # A validation set holds few wrong automatic decisions, so its optimum is
        # noisy exactly where errors are expensive. Never decide automatically
        # below the threshold the costs themselves imply.
        res["tau_auto_tuned"], res["tau_none_tuned"] = res["tau_auto"], res["tau_none"]
        res["tau_auto"] = max(res["tau_auto"], round(res["bayes_tau_auto"], 4))
        # Likewise for abstaining: the labelled captures hold far more unregistered
        # vehicles (15%) than the roads do, so the tuned abstain band is too eager
        # on real data. Abstain only when the costs themselves say so.
        res["tau_none"] = max(res["tau_none"], round(res["bayes_tau_none"], 4))
        self.tau_auto, self.tau_none = res["tau_auto"], res["tau_none"]
        return res

    def decide_probs(self, p: np.ndarray) -> Tuple[int, float, float, str]:
        """(index of best candidate or -1, p_top, p_none, band) for one probability vector."""
        p_none = float(p[-1])
        if len(p) == 1:
            return -1, 0.0, p_none, BAND_ABSTAIN
        i = int(np.argmax(p[:-1]))
        return i, float(p[i]), p_none, decide(float(p[i]), p_none, self.tau_auto, self.tau_none)

    # ------------------------------------------------------------------
    def to_json(self) -> Dict:
        return {"feature_names": self.feature_names, "none_names": self.none_names,
                "w": self.w.tolist(), "b": self.b.tolist(), "mu": self.mu.tolist(),
                "sd": self.sd.tolist(), "gmu": self.gmu.tolist(), "gsd": self.gsd.tolist(),
                "temperature": self.temperature, "tau_auto": self.tau_auto,
                "tau_none": self.tau_none, "l2": self.l2, "report": self.report}

    @classmethod
    def from_json(cls, d: Dict) -> "ConditionalLogit":
        m = cls(d["feature_names"], d["none_names"], d.get("l2", 0.05))
        m.w, m.b = np.array(d["w"]), np.array(d["b"])
        m.mu, m.sd = np.array(d["mu"]), np.array(d["sd"])
        m.gmu, m.gsd = np.array(d["gmu"]), np.array(d["gsd"])
        m.temperature, m.tau_auto, m.tau_none = d["temperature"], d["tau_auto"], d["tau_none"]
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
