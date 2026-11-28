"""Thermophysical properties of dry air at moderate pressure.

Models (documented, not tabulated guesses):
- Density: ideal gas, rho = p / (R_air T).
- Dynamic viscosity: Sutherland's law, mu0 = 1.716e-5 Pa s, T0 = 273.15 K, S = 110.4 K.
- Thermal conductivity: Sutherland-form fit, k0 = 0.0241 W/(m K), T0 = 273.15 K, S = 194 K.
  (F. M. White, *Viscous Fluid Flow*, 3rd ed., Table 1-2/1-3.)
- Specific heat: constant 1007 J/(kg K). Incropera Table A.4 gives 1006-1009 J/(kg K)
  between 250 K and 400 K, so the constant is within ~0.3 % in that band.
- Volumetric expansion coefficient: ideal gas, beta = 1 / T.

Spot check at 300 K against Incropera et al., *Fundamentals of Heat and Mass Transfer*,
7th ed., Table A.4 (k = 0.0263, mu = 184.6e-7, Pr = 0.707): see tests/test_primitives.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from .constants import R_AIR, STANDARD_PRESSURE

VALID_RANGE_K = (200.0, 600.0)
CP_AIR = 1007.0  # J/(kg K)


def density(T: float, p: float = STANDARD_PRESSURE) -> float:
    return p / (R_AIR * T)


def viscosity(T: float) -> float:
    return 1.716e-5 * (T / 273.15) ** 1.5 * (273.15 + 110.4) / (T + 110.4)


def conductivity(T: float) -> float:
    return 0.0241 * (T / 273.15) ** 1.5 * (273.15 + 194.0) / (T + 194.0)


@dataclass(frozen=True)
class AirProperties:
    T: float  # K, evaluation (film) temperature
    p: float  # Pa
    rho: float  # kg/m^3
    mu: float  # Pa s
    k: float  # W/(m K)
    cp: float  # J/(kg K)

    @property
    def nu(self) -> float:  # kinematic viscosity, m^2/s
        return self.mu / self.rho

    @property
    def alpha(self) -> float:  # thermal diffusivity, m^2/s
        return self.k / (self.rho * self.cp)

    @property
    def pr(self) -> float:
        return self.mu * self.cp / self.k

    @property
    def beta(self) -> float:  # 1/K
        return 1.0 / self.T

    @property
    def in_valid_range(self) -> bool:
        return VALID_RANGE_K[0] <= self.T <= VALID_RANGE_K[1]


def properties(T: float, p: float = STANDARD_PRESSURE) -> AirProperties:
    if T <= 0:
        raise ValueError(f"Air property evaluation requires T > 0 K (got {T} K)")
    # Memoised on T rounded to 0.1 mK: the resulting relative property error is < 1e-6.
    return _properties(round(T, 4), p)


@lru_cache(maxsize=4096)
def _properties(T: float, p: float) -> AirProperties:
    return AirProperties(T=T, p=p, rho=density(T, p), mu=viscosity(T), k=conductivity(T), cp=CP_AIR)
