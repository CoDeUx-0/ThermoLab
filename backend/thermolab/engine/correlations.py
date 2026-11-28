"""Convection heat-transfer-coefficient correlations for air.

Every function returns a :class:`ConvectionEstimate` that records the correlation used,
its dimensionless groups and whether the inputs fall inside the published validity range.
Out-of-range evaluations are still returned (so the solver can proceed) but are flagged,
and the flag is surfaced to the user as a warning.

References (Incropera, DeWitt, Bergman, Lavine, *Fundamentals of Heat and Mass Transfer*,
7th ed., Wiley 2011):
- Eq. 9.27  Churchill & Chu, vertical plate, laminar form (Ra <= 1e9; slightly better accuracy).
- Eq. 9.26  Churchill & Chu, vertical plate, all Ra (used above 1e9).
- Eq. 9.45  Bar-Cohen & Rohsenow (1984), vertical parallel-plate channels (fin arrays), symmetric
            isothermal plates: Nu_S = [576/(Ra_S S/L)^2 + 2.87/(Ra_S S/L)^1/2]^-1/2.
- Eq. 9.47  Optimum spacing of isothermal parallel plates, S_opt = 2.71 (Ra_S / (S^3 L))^-1/4.

Forced convection through plate-fin channels: Teertstra, Yovanovich & Culham (2000), "Analytical
forced convection modeling of plate fin heat sinks", J. Electronics Manufacturing 10(4) — composite
of fully developed and developing-flow limits, valid 0.26 < Re_b* < 175.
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
    """Churchill & Chu, vertical plate. L = plate height.

    Laminar form (Incropera Eq. 9.27) for Ra <= 1e9, full-range form (Eq. 9.26) above.
    """
    _check_length(L)
    ra, props = rayleigh(Ts, Tinf, L, p)
    pr = props.pr
    if ra <= 1e9:
        nu = 0.68 + 0.670 * ra**0.25 / (1 + (0.492 / pr) ** (9 / 16)) ** (4 / 9)
        name, ref = "Churchill-Chu, vertical plate, laminar (natural)", "Incropera 7th ed., Eq. 9.27"
    else:
        nu = (0.825 + 0.387 * ra ** (1 / 6) / (1 + (0.492 / pr) ** (9 / 16)) ** (8 / 27)) ** 2
        name, ref = "Churchill-Chu, vertical plate (natural)", "Incropera 7th ed., Eq. 9.26"
    est = ConvectionEstimate(
        h=nu * props.k / L,
        correlation=name,
        reference=ref,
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


def natural_fin_channel(
    Ts: float, Tinf: float, spacing: float, length: float, p: float = air.STANDARD_PRESSURE
) -> ConvectionEstimate:
    """Bar-Cohen & Rohsenow composite for vertical isothermal parallel plates (Incropera Eq. 9.45).

    spacing = gap S between adjacent fins, length = plate height L along the (vertical) channel.
    h is referred to the plate surface: h = Nu_S k / S.
    """
    _check_length(spacing)
    _check_length(length)
    ra_s, props = rayleigh(Ts, Tinf, spacing, p)
    x = ra_s * spacing / length
    nu = (576.0 / x**2 + 2.87 / x**0.5) ** -0.5
    est = ConvectionEstimate(
        h=nu * props.k / spacing,
        correlation="Bar-Cohen & Rohsenow, vertical parallel-plate channels (natural)",
        reference="Incropera 7th ed., Eq. 9.45 (symmetric isothermal plates)",
        nu=nu, length_m=spacing, film_temperature_k=props.T, ra=ra_s,
    )
    _air_range_note(est, props)
    return est


def optimum_plate_spacing(Ts: float, Tinf: float, length: float, p: float = air.STANDARD_PRESSURE) -> float:
    """Spacing that maximises heat transfer from an isothermal plate array (Incropera Eq. 9.47)."""
    _check_length(length)
    props = air.properties(0.5 * (Ts + Tinf), p)
    dT = max(abs(Ts - Tinf), MIN_DELTA_T)
    ra_over_s3 = G0 * props.beta * dT / (props.nu * props.alpha)  # Ra_S / S^3
    return 2.71 * (ra_over_s3 / length) ** -0.25


def forced_fin_channel(
    Ts: float, Tinf: float, channel_velocity: float, spacing: float, length: float,
    p: float = air.STANDARD_PRESSURE,
) -> ConvectionEstimate:
    """Teertstra, Yovanovich & Culham (2000) composite model for plate-fin channels.

    Re_b* = (V b / nu)(b / L);
    Nu_b = [ (Re_b* Pr / 2)^-3 + (0.664 sqrt(Re_b*) Pr^1/3 sqrt(1 + 3.65 / sqrt(Re_b*)))^-3 ]^-1/3
    with b the channel spacing, V the mean channel velocity, L the flow length. h = Nu_b k / b.
    """
    _check_length(spacing)
    _check_length(length)
    if channel_velocity <= 0:
        raise ValueError("Forced convection requires a positive velocity")
    props = air.properties(0.5 * (Ts + Tinf), p)
    re_star = channel_velocity * spacing / props.nu * spacing / length
    pr = props.pr
    fd = re_star * pr / 2
    dev = 0.664 * re_star**0.5 * pr ** (1 / 3) * (1 + 3.65 / re_star**0.5) ** 0.5
    nu = (fd**-3 + dev**-3) ** (-1 / 3)
    valid = 0.26 <= re_star <= 175
    est = ConvectionEstimate(
        h=nu * props.k / spacing,
        correlation="Teertstra et al., plate-fin channel flow (forced)",
        reference="Teertstra, Yovanovich & Culham, J. Electron. Manuf. 10 (2000)",
        nu=nu, length_m=spacing, film_temperature_k=props.T, re=re_star, valid=valid,
    )
    if not valid:
        est.notes.append(f"Re_b* = {re_star:.3g} outside correlation range [0.26, 175]")
    _air_range_note(est, props)
    return est


def _check_length(L: float) -> None:
    if not (L > 0):
        raise ValueError(f"Characteristic length must be positive (got {L} m)")


def _air_range_note(est: ConvectionEstimate, props: air.AirProperties) -> None:
    if not props.in_valid_range:
        est.valid = False
        est.notes.append(
            f"Film temperature {props.T:.1f} K outside air-property model range {air.VALID_RANGE_K}"
        )
