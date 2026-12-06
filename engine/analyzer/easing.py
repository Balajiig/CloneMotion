"""Ease models (GSAP names + cubic-bezier approximations) and a least-squares fitter.

Model of a 1-D or 2-D track between a fixed endpoint F and a free endpoint F + D:
  fixed end   (entry, arrives at rest):  y(t) = F + D * (1 - e(p))
  fixed start (exit, leaves from rest):  y(t) = F + D * e(p)
with p = clip((t - t0) / dur, 0, 1). For each (model, t0, dur) on a grid, D is solved in closed form;
the best model minimises SSE. Error is reported as RMSE / observed range (0 = perfect).
"""
from __future__ import annotations

import numpy as np

C1 = 1.70158
C3 = C1 + 1


def _in(n):
    return lambda p: p ** n


def _out(n):
    return lambda p: 1 - (1 - p) ** n


def _inout(n):
    return lambda p: np.where(p < 0.5, 2 ** (n - 1) * p ** n, 1 - (-2 * p + 2) ** n / 2)


def _expo_in(p):
    return np.where(p <= 0, 0.0, 2.0 ** (10 * p - 10))


def _expo_out(p):
    return np.where(p >= 1, 1.0, 1 - 2.0 ** (-10 * p))


def _expo_inout(p):
    lo = np.where(p <= 0, 0.0, 2.0 ** (20 * p - 10) / 2)
    hi = np.where(p >= 1, 1.0, (2 - 2.0 ** (-20 * p + 10)) / 2)
    return np.where(p < 0.5, lo, hi)


# name: (family, fn, cubic-bezier)
MODELS = {
    "linear": ("linear", lambda p: p, (0, 0, 1, 1)),
    "sine.in": ("ease-in", lambda p: 1 - np.cos(p * np.pi / 2), (0.12, 0, 0.39, 0)),
    "sine.out": ("ease-out", lambda p: np.sin(p * np.pi / 2), (0.61, 1, 0.88, 1)),
    "sine.inOut": ("ease-in-out", lambda p: -(np.cos(np.pi * p) - 1) / 2, (0.37, 0, 0.63, 1)),
    "power1.in": ("ease-in", _in(2), (0.11, 0, 0.5, 0)),
    "power1.out": ("ease-out", _out(2), (0.5, 1, 0.89, 1)),
    "power1.inOut": ("ease-in-out", _inout(2), (0.45, 0, 0.55, 1)),
    "power2.in": ("ease-in", _in(3), (0.32, 0, 0.67, 0)),
    "power2.out": ("ease-out", _out(3), (0.33, 1, 0.68, 1)),
    "power2.inOut": ("ease-in-out", _inout(3), (0.65, 0, 0.35, 1)),
    "power3.in": ("ease-in", _in(4), (0.5, 0, 0.75, 0)),
    "power3.out": ("ease-out", _out(4), (0.25, 1, 0.5, 1)),
    "power3.inOut": ("ease-in-out", _inout(4), (0.76, 0, 0.24, 1)),
    "expo.in": ("expo", _expo_in, (0.7, 0, 0.84, 0)),
    "expo.out": ("expo", _expo_out, (0.16, 1, 0.3, 1)),
    "expo.inOut": ("expo", _expo_inout, (0.87, 0, 0.13, 1)),
    "back.in": ("back", lambda p: C3 * p ** 3 - C1 * p ** 2, (0.36, 0, 0.66, -0.56)),
    "back.out": ("back", lambda p: 1 + C3 * (p - 1) ** 3 + C1 * (p - 1) ** 2, (0.34, 1.56, 0.64, 1)),
}


def ease(name: str, p):
    return MODELS[name][1](np.clip(np.asarray(p, float), 0, 1))


def bezier_str(name: str) -> str:
    return "cubic-bezier({},{},{},{})".format(*MODELS[name][2])


def fit(t, y, fixed, fixed_is_end: bool, t0_grid, dur_grid, D=None) -> dict | None:
    """Fit y(t) (N x d) with one endpoint fixed. Returns best model or None if there is no signal.

    With D given, both endpoints are fixed and only (model, t0, dur) are searched.
    """
    t = np.asarray(t, float)
    y = np.asarray(y, float).reshape(len(t), -1)
    r = y - np.asarray(fixed, float).reshape(1, -1)
    rng = float(np.max(np.ptp(y, axis=0))) if len(t) > 1 else 0.0
    if rng <= 1e-9 or len(t) < 3:
        return None
    t0s, durs = np.meshgrid(np.asarray(t0_grid, float), np.asarray(dur_grid, float), indexing="ij")
    t0s, durs = t0s.ravel(), durs.ravel()
    ok = durs > 0
    t0s, durs = t0s[ok], durs[ok]
    p = np.clip((t[None, :] - t0s[:, None]) / durs[:, None], 0, 1)
    best = None
    for name, (family, fn, _) in MODELS.items():
        e = fn(p)
        b = (1 - e) if fixed_is_end else e
        den = (b * b).sum(1)
        good = den > 1e-9
        if D is None:
            d = np.zeros((len(b), r.shape[1]))
            d[good] = (b[good] @ r) / den[good, None]
        else:
            d = np.broadcast_to(np.asarray(D, float).reshape(1, -1), (len(b), r.shape[1]))
            good = np.ones(len(b), bool)
        sse = ((r[None] - b[:, :, None] * d[:, None, :]) ** 2).sum((1, 2))
        sse[~good] = np.inf
        g = int(np.argmin(sse))
        if best is None or sse[g] < best["sse"] - 1e-12:
            best = {"ease": name, "family": family, "t0": float(t0s[g]), "dur": float(durs[g]),
                    "D": d[g].tolist(), "sse": float(sse[g])}
    best["err"] = float(np.sqrt(best["sse"] / len(t)) / rng)
    best["bezier"] = bezier_str(best["ease"])
    del best["sse"]
    return best


def quality(err: float) -> tuple[str, float]:
    """Map relative fit error to (src, conf): good fits are measured, poor ones only inferred."""
    if err <= 0.03:
        return "measured", round(max(0.6, 0.95 - err * 8), 2)
    if err <= 0.08:
        return "inferred", round(0.55 - (err - 0.03) * 4, 2)
    return "inferred", 0.25
