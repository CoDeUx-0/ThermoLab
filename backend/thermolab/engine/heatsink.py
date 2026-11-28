"""Plate-fin heat sink relations: array geometry, fin efficiency, overall surface efficiency
and base spreading resistance. Pure functions; no network or project dependencies.

References
- Incropera et al., *Fundamentals of Heat and Mass Transfer*, 7th ed.:
    Eq. 3.86/3.89  straight fin of uniform cross-section, corrected length Lc = H + t/2,
                   eta_f = tanh(m Lc) / (m Lc),  m = sqrt(2h / (k t))  (fin width >> thickness)
    Eq. 3.102/3.103  overall surface efficiency eta_o = 1 - (N A_f / A_t)(1 - eta_f)
- Lee, Song, Au & Moran (1995), "Constriction/spreading resistance model for electronics
  packaging", ASME/JSME Thermal Engineering Conference, Vol. 4, pp. 199-206:
    eps = a/b, tau = t/b, Bi = h b / k, lambda_c = pi + 1/(sqrt(pi) eps),
    Phi_c = (tanh(lambda_c tau) + lambda_c/Bi) / (1 + (lambda_c/Bi) tanh(lambda_c tau)),
    psi_avg = (1/2)(1 - eps)^(3/2) Phi_c,  R_sp = psi_avg / (sqrt(pi) k a)
  with a, b the radii of circles of equal area to the source and the plate.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class FinArray:
    length_m: float  # fin length along the channels (flow length)
    width_m: float  # base width across the fins
    base_thickness_m: float
    fin_count: int
    fin_height_m: float
    fin_thickness_m: float

    @property
    def spacing_m(self) -> float:
        """Clear gap between adjacent fins (fins flush with both base edges)."""
        return (self.width_m - self.fin_count * self.fin_thickness_m) / (self.fin_count - 1)

    @property
    def corrected_height_m(self) -> float:
        return self.fin_height_m + self.fin_thickness_m / 2

    @property
    def fin_area_m2(self) -> float:
        """Convective area of one fin (two faces, corrected length for the tip)."""
        return 2 * self.length_m * self.corrected_height_m

    @property
    def base_exposed_area_m2(self) -> float:
        return self.length_m * self.width_m - self.fin_count * self.fin_thickness_m * self.length_m

    @property
    def total_area_m2(self) -> float:
        return self.fin_count * self.fin_area_m2 + self.base_exposed_area_m2

    @property
    def footprint_m2(self) -> float:
        return self.length_m * self.width_m

    @property
    def solid_volume_m3(self) -> float:
        return self.footprint_m2 * self.base_thickness_m + self.fin_count * self.fin_thickness_m * self.fin_height_m * self.length_m

    @property
    def open_fraction(self) -> float:
        """Open (channel) fraction of the frontal area normal to the channels."""
        return (self.fin_count - 1) * self.spacing_m / self.width_m

    def envelope_radiating_area_m2(self) -> float:
        """Outer envelope excluding the mounting face: fin-tip plane + 2 sides + 2 open ends.

        Fin-to-fin view factors make interior fin faces radiate mostly to each other, so the
        envelope is the usual estimate of the area that radiates to distant surroundings.
        """
        h = self.base_thickness_m + self.fin_height_m
        return self.footprint_m2 + 2 * h * self.length_m + 2 * h * self.width_m


def validate_array(fa: FinArray) -> list[str]:
    errs = []
    for name, v in (("length", fa.length_m), ("width", fa.width_m), ("base thickness", fa.base_thickness_m),
                    ("fin height", fa.fin_height_m), ("fin thickness", fa.fin_thickness_m)):
        if not v > 0:
            errs.append(f"{name} must be positive")
    if fa.fin_count < 2:
        errs.append("at least two fins are required")
    elif fa.fin_thickness_m > 0 and fa.width_m > 0 and not fa.spacing_m > 0:
        errs.append("fins do not fit across the base (fin count x fin thickness >= base width)")
    return errs


def fin_efficiency(h: float, k: float, fin_thickness: float, corrected_height: float) -> tuple[float, float]:
    """Return (eta_f, m) for a straight rectangular fin, adiabatic tip with corrected length."""
    if h <= 0:
        return 1.0, 0.0
    m = math.sqrt(2 * h / (k * fin_thickness))
    mL = m * corrected_height
    return (math.tanh(mL) / mL if mL > 1e-9 else 1.0), m


def overall_efficiency(fa: FinArray, eta_f: float) -> float:
    return 1 - (fa.fin_count * fa.fin_area_m2 / fa.total_area_m2) * (1 - eta_f)


@dataclass(frozen=True)
class Spreading:
    r_1d_k_w: float  # through-thickness conduction over the full base area
    r_spreading_k_w: float  # additional constriction/spreading resistance (source-average temperature)
    epsilon: float
    tau: float
    biot: float

    @property
    def total_k_w(self) -> float:
        return self.r_1d_k_w + self.r_spreading_k_w


def spreading_resistance(source_area: float, plate_area: float, thickness: float, k: float, h_eff: float) -> Spreading:
    """Lee et al. (1995) average-temperature spreading resistance of a centred source on a plate
    cooled on its opposite face by an effective coefficient h_eff (W/m^2K, referred to the plate area)."""
    if not (source_area > 0 and plate_area > 0 and thickness > 0 and k > 0):
        raise ValueError("spreading_resistance requires positive areas, thickness and conductivity")
    r_1d = thickness / (k * plate_area)
    a = math.sqrt(source_area / math.pi)
    b = math.sqrt(plate_area / math.pi)
    eps = min(a / b, 1.0)
    tau = thickness / b
    bi = max(h_eff, 1e-9) * b / k
    if eps >= 1.0:
        return Spreading(r_1d, 0.0, 1.0, tau, bi)
    lam = math.pi + 1 / (math.sqrt(math.pi) * eps)
    th = math.tanh(lam * tau)
    phi = (th + lam / bi) / (1 + (lam / bi) * th)
    psi = 0.5 * (1 - eps) ** 1.5 * phi
    return Spreading(r_1d, psi / (math.sqrt(math.pi) * k * a), eps, tau, bi)
