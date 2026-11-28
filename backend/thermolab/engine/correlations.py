"""Convection heat-transfer-coefficient correlations for air.

Every function returns a :class:`ConvectionEstimate` that records the correlation used,
its dimensionless groups and whether the inputs fall inside the published validity range.
Out-of-range evaluations are still returned (so the solver can proceed) but are flagged,
and the flag is surfaced to the user as a warning.

References (Incropera, DeWitt, Bergman, Lavine, *Fundamentals of Heat and Mass Transfer*,
7th ed., Wiley 2011):
- Eq. 9.26  Churchill & Chu, vertical plate, all Ra.
- Eq. 9.30/9.31  Horizontal plate, upper surface of hot plate (or lower surface of cold plate).
- Eq. 9.32  Horizontal plate, lower surface of hot plate (or upper surface of cold plate).
- Eq. 7.30  Laminar flat plate, average Nu (isothermal surface).
- Eq. 7.38  Mixed laminar/turbulent flat plate, Re_x,c = 5e5.
- Eq. 9.66  Mixed convection, Nu^n = Nu_F^n + Nu_N^n with n = 3 (assisting/transverse).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from . import air
from .constants import G0

# Regularisation: natural-convection h -> 0 as dT -> 0, which makes an all-ambient
# initial guess singular. Correlations are evaluated with |dT| >= this value. At converged
# states with meaningful temperature differences this has no effect.
MIN_DELTA_T = 1e-2  # K

Orientation = Literal["vertical", "horizontal_up", "horizontal_down"]


@dataclass
class ConvectionEstimate:
    h: float  # W/(m^2 K)
    correlation: str
    reference: str
    nu: float
    length_m: float
    film_temperature_k: float
    ra: float | None = None
    re: float | None = None
    valid: bool = True
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "h_w_m2k": self.h,
            "correlation": self.correlation,
            "reference": self.reference,
            "nusselt": self.nu,
            "characteristic_length_m": self.length_m,
            "film_temperature_k": self.film_temperature_k,
            "rayleigh": self.ra,
            "reynolds": self.re,
            "within_validity_range": self.valid,
            "notes": list(self.notes),
        }


def rayleigh(Ts: float, Tinf: float, L: float, p: float = air.STANDARD_PRESSURE) -> tuple[float, air.AirProperties]:
    Tf = 0.5 * (Ts + Tinf)
    props = air.properties(Tf, p)
    dT = max(abs(Ts - Tinf), MIN_DELTA_T)
    ra = G0 * props.beta * dT * L**3 / (props.nu * props.alpha)
    return ra, props


def natural_vertical_plate(Ts: float, Tinf: float, L: float, p: float = air.STANDARD_PRESSURE) -> ConvectionEstimate:
    """Churchill & Chu (1975), Incropera Eq. 9.26. L = plate height."""
    _check_length(L)
    ra, props = rayleigh(Ts, Tinf, L, p)
    pr = props.pr
    nu = (0.825 + 0.387 * ra ** (1 / 6) / (1 + (0.492 / pr) ** (9 / 16)) ** (8 / 27)) ** 2
    est = ConvectionEstimate(
        h=nu * props.k / L,
        correlation="Churchill-Chu, vertical plate (natural)",
        reference="Incropera 7th ed., Eq. 9.26",
        nu=nu,
        length_m=L,
        film_temperature_k=props.T,
        ra=ra,
        valid=ra <= 1e12,
    )
    if ra > 1e12:
        est.notes.append(f"Ra = {ra:.3g} exceeds 1e12")
    _air_range_note(est, props)
    return est


def natural_horizontal_plate(
    Ts: float,
    Tinf: float,
    L: float,
    surface_faces_up: bool,
    p: float = air.STANDARD_PRESSURE,
) -> ConvectionEstimate:
    """Horizontal plate, Incropera Eqs. 9.30-9.32. L = A_s / P (area over perimeter).

    'Enhanced' configuration: hot surface facing up, or cold surface facing down.
    'Reduced' configuration: hot surface facing down, or cold surface facing up.
    """
    _check_length(L)
    ra, props = rayleigh(Ts, Tinf, L, p)
    hot = Ts >= Tinf
    enhanced = hot == surface_faces_up
    notes: list[str] = []
    if enhanced:
        if ra <= 1e7:
            nu = 0.54 * ra**0.25
            valid = ra >= 1e4
            corr = "Horizontal plate, upper surface hot / lower surface cold: Nu = 0.54 Ra^1/4"
            ref = "Incropera 7th ed., Eq. 9.30"
            if not valid:
                notes.append(f"Ra = {ra:.3g} below correlation range [1e4, 1e7]; extrapolated")
        else:
            nu = 0.15 * ra ** (1 / 3)
            valid = ra <= 1e11
            corr = "Horizontal plate, upper surface hot / lower surface cold: Nu = 0.15 Ra^1/3"
            ref = "Incropera 7th ed., Eq. 9.31"
            if not valid:
                notes.append(f"Ra = {ra:.3g} above correlation range [1e7, 1e11]")
    else:
        nu = 0.52 * ra**0.2
        valid = 1e4 <= ra <= 1e9
        corr = "Horizontal plate, lower surface hot / upper surface cold: Nu = 0.52 Ra^1/5"
        ref = "Incropera 7th ed., Eq. 9.32"
        if not valid:
            notes.append(f"Ra = {ra:.3g} outside correlation range [1e4, 1e9]; extrapolated")
    est = ConvectionEstimate(
        h=nu * props.k / L, correlation=corr, reference=ref, nu=nu, length_m=L,
        film_temperature_k=props.T, ra=ra, valid=valid, notes=notes,
    )
    _air_range_note(est, props)
    return est


def forced_flat_plate(
    Ts: float, Tinf: float, velocity: float, L: float, p: float = air.STANDARD_PRESSURE
) -> ConvectionEstimate:
    """Average Nu for parallel flow over an isothermal flat plate of length L."""
    _check_length(L)
    if velocity <= 0:
        raise ValueError("Forced convection requires a positive velocity")
    props = air.properties(0.5 * (Ts + Tinf), p)
    re = velocity * L / props.nu
    pr = props.pr
    notes: list[str] = []
    if re <= 5e5:
        nu = 0.664 * re**0.5 * pr ** (1 / 3)
        corr = "Flat plate, laminar: Nu = 0.664 Re^1/2 Pr^1/3"
        ref = "Incropera 7th ed., Eq. 7.30"
        valid = True
    else:
        nu = (0.037 * re**0.8 - 871.0) * pr ** (1 / 3)
        corr = "Flat plate, mixed laminar/turbulent: Nu = (0.037 Re^4/5 - 871) Pr^1/3"
        ref = "Incropera 7th ed., Eq. 7.38"
        valid = re <= 1e8
        if not valid:
            notes.append(f"Re = {re:.3g} above 1e8")
    est = ConvectionEstimate(
        h=nu * props.k / L, correlation=corr, reference=ref, nu=nu, length_m=L,
        film_temperature_k=props.T, re=re, valid=valid, notes=notes,
    )
    _air_range_note(est, props)
    return est


def mixed(natural: ConvectionEstimate, forced: ConvectionEstimate) -> ConvectionEstimate:
    """Combine natural and forced estimates, Nu^3 = Nu_F^3 + Nu_N^3 (Incropera Eq. 9.66).

    Both estimates are combined at the h level (each already carries its own k/L), which
    is equivalent when they share a characteristic length and conservative otherwise.
    """
    h = (natural.h**3 + forced.h**3) ** (1 / 3)
    return ConvectionEstimate(
        h=h,
        correlation=f"Mixed convection (n = 3): [{forced.correlation}] + [{natural.correlation}]",
        reference="Incropera 7th ed., Eq. 9.66",
        nu=h * forced.length_m / air.conductivity(forced.film_temperature_k),
        length_m=forced.length_m,
        film_temperature_k=forced.film_temperature_k,
        ra=natural.ra,
        re=forced.re,
        valid=natural.valid and forced.valid,
        notes=natural.notes + forced.notes,
    )


def natural(orientation: Orientation, Ts: float, Tinf: float, L: float, p: float) -> ConvectionEstimate:
    if orientation == "vertical":
        return natural_vertical_plate(Ts, Tinf, L, p)
    return natural_horizontal_plate(Ts, Tinf, L, surface_faces_up=(orientation == "horizontal_up"), p=p)


def _check_length(L: float) -> None:
    if not (L > 0):
        raise ValueError(f"Characteristic length must be positive (got {L} m)")


def _air_range_note(est: ConvectionEstimate, props: air.AirProperties) -> None:
    if not props.in_valid_range:
        est.valid = False
        est.notes.append(
            f"Film temperature {props.T:.1f} K outside air-property model range {air.VALID_RANGE_K}"
        )
