"""Fundamental heat-transfer relationships (SI units throughout).

Each function validates its inputs and raises ``ValueError`` on physically invalid values;
nothing is silently clamped or defaulted.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from .constants import SIGMA


def _positive(name: str, value: float) -> None:
    if not (value > 0) or not math.isfinite(value):
        raise ValueError(f"{name} must be a positive finite number (got {value})")


def _non_negative(name: str, value: float) -> None:
    if not (value >= 0) or not math.isfinite(value):
        raise ValueError(f"{name} must be a non-negative finite number (got {value})")


# --- Conduction -------------------------------------------------------------------------

def fourier_heat_rate(k: float, area: float, dT_dx: float) -> float:
    """Fourier's law, Q = -k A dT/dx  [W]. Positive Q flows toward +x."""
    _positive("Thermal conductivity k", k)
    _positive("Area A", area)
    return -k * area * dT_dx


def conduction_resistance(length: float, k: float, area: float) -> float:
    """Plane-wall 1D conduction resistance, R = L / (k A)  [K/W]."""
    _positive("Length L", length)
    _positive("Thermal conductivity k", k)
    _positive("Area A", area)
    return length / (k * area)


def series_resistance(resistances: Sequence[float]) -> float:
    if not resistances:
        raise ValueError("At least one resistance is required")
    for r in resistances:
        _non_negative("Resistance", r)
    return float(sum(resistances))


def parallel_resistance(resistances: Sequence[float]) -> float:
    if not resistances:
        raise ValueError("At least one resistance is required")
    for r in resistances:
        _positive("Resistance in a parallel set", r)
    return 1.0 / sum(1.0 / r for r in resistances)


# --- Convection -------------------------------------------------------------------------

def newton_cooling(h: float, area: float, T_surface: float, T_fluid: float) -> float:
    """Newton's law of cooling, Q = h A (Ts - Tf)  [W]."""
    _non_negative("Heat transfer coefficient h", h)
    _positive("Area A", area)
    return h * area * (T_surface - T_fluid)


def convection_resistance(h: float, area: float) -> float:
    """R = 1 / (h A)  [K/W]."""
    _positive("Heat transfer coefficient h", h)
    _positive("Area A", area)
    return 1.0 / (h * area)


# --- Radiation --------------------------------------------------------------------------

def radiation_heat_rate(emissivity: float, area: float, T_surface: float, T_surroundings: float) -> float:
    """Grey small surface in large isothermal surroundings,
    Q = eps sigma A (Ts^4 - Tsur^4)  [W]. Temperatures in kelvin."""
    if not 0 <= emissivity <= 1:
        raise ValueError(f"Emissivity must lie in [0, 1] (got {emissivity})")
    _positive("Area A", area)
    _positive("Surface temperature (K)", T_surface)
    _positive("Surroundings temperature (K)", T_surroundings)
    return emissivity * SIGMA * area * (T_surface**4 - T_surroundings**4)


def radiation_conductance(emissivity: float, area: float, T_surface: float, T_surroundings: float) -> float:
    """Exact secant conductance G_rad such that Q = G_rad (Ts - Tsur):
    G_rad = eps sigma A (Ts^2 + Tsur^2)(Ts + Tsur)  [W/K]."""
    if not 0 <= emissivity <= 1:
        raise ValueError(f"Emissivity must lie in [0, 1] (got {emissivity})")
    _positive("Area A", area)
    return emissivity * SIGMA * area * (T_surface**2 + T_surroundings**2) * (T_surface + T_surroundings)


# --- Advection / ventilation -------------------------------------------------------------

def airflow_heat_removal(rho: float, cp: float, volumetric_flow: float, delta_T: float) -> float:
    """Q = rho cp V_dot dT  [W]."""
    _positive("Density rho", rho)
    _positive("Specific heat cp", cp)
    _non_negative("Volumetric flow rate", volumetric_flow)
    return rho * cp * volumetric_flow * delta_T


# --- Storage ----------------------------------------------------------------------------

def thermal_capacitance(rho: float, cp: float, volume: float) -> float:
    """C = rho cp V  [J/K]."""
    _positive("Density rho", rho)
    _positive("Specific heat cp", cp)
    _positive("Volume V", volume)
    return rho * cp * volume
