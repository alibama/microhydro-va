"""Small-wind energy model on the Global Wind Atlas Weibull grid.

Hub-height wind: Weibull A and k are given at 50 m and 100 m. The 10 m layer is
not usable here (it sits inside the forest canopy over most of both counties),
so A is scaled from 50 m with the cell's own 50->100 m shear exponent
(power law, clamped to 0.10-0.45) and k is held at the 50 m value below 50 m.

Turbine: a generic curve P(v) = min(rated, 0.5 rho (pi D^2/4) Cp v^3) between
cut-in and cut-out speeds. Annual energy integrates that curve over the cell's
Weibull distribution, then takes off availability/wake/icing losses.
"""
from __future__ import annotations

import math

import numpy as np

PRESETS = {
    "Home (10 kW, 7 m rotor)": dict(rated_kw=10, rotor_m=7.0, hub_m=30, cut_in=3.0, cut_out=25.0),
    "Farm (50 kW, 19 m rotor)": dict(rated_kw=50, rotor_m=19.0, hub_m=37, cut_in=3.0, cut_out=25.0),
    "Community (100 kW, 24 m rotor)": dict(rated_kw=100, rotor_m=24.0, hub_m=37, cut_in=3.0, cut_out=25.0),
}

V = np.arange(0.25, 30.0, 0.25, dtype="float64")  # integration bins (m/s)
DV = 0.25


def power_curve(rated_kw, rotor_m, cut_in, cut_out, cp=0.32, rho=1.17):
    area = math.pi * rotor_m**2 / 4
    p = 0.5 * rho * area * cp * V**3 / 1000.0
    p = np.minimum(p, rated_kw)
    p[(V < cut_in) | (V > cut_out)] = 0.0
    return p


def hub_weibull(w: dict, hub_m: float):
    A50, A100, k50, k100 = w["A50"], w["A100"], w["k50"], w["k100"]
    with np.errstate(divide="ignore", invalid="ignore"):
        alpha = np.clip(np.log(A100 / A50) / math.log(2.0), 0.10, 0.45)
    if hub_m <= 50:
        A = A50 * (hub_m / 50.0) ** alpha
        k = k50
    else:
        t = (hub_m - 50) / 50.0
        A = A50 * (hub_m / 50.0) ** alpha
        k = k50 + (k100 - k50) * min(t, 1.0)
    return A, k


def mean_speed(A, k):
    # Gamma(1+1/k) via math.lgamma, vectorised
    g = np.exp(np.vectorize(math.lgamma, otypes=[float])(1 + 1 / np.where(np.isfinite(k) & (k > 0), k, 2.0)))
    return A * g


def annual_energy(A, k, curve, losses=0.15, chunk=20000):
    """Annual kWh for each (A, k) pair (1-D arrays)."""
    A = np.asarray(A, dtype="float64").ravel()
    k = np.asarray(k, dtype="float64").ravel()
    out = np.full(A.shape, np.nan)
    ok = np.isfinite(A) & np.isfinite(k) & (A > 0) & (k > 0)
    idx = np.flatnonzero(ok)
    for s in range(0, len(idx), chunk):
        i = idx[s:s + chunk]
        a = A[i][:, None]
        kk = k[i][:, None]
        x = V[None, :] / a
        pdf = (kk / a) * x ** (kk - 1) * np.exp(-(x**kk))
        out[i] = (pdf * curve[None, :]).sum(axis=1) * DV * 8766.0 * (1 - losses)
    return out
