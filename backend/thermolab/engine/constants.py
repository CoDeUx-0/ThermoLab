"""Physical constants used by the engine. All values SI.

Sources:
- Stefan-Boltzmann constant: CODATA 2018 exact value (derived from exact h, k, c).
- Standard gravity: CGPM 1901 conventional value.
- Specific gas constant of dry air: R_univ / M_air with M_air = 28.9647 g/mol
  (U.S. Standard Atmosphere, 1976).
"""

SIGMA = 5.670374419e-8  # W/(m^2 K^4)
G0 = 9.80665  # m/s^2
R_AIR = 287.05  # J/(kg K)
STANDARD_PRESSURE = 101_325.0  # Pa
ZERO_CELSIUS = 273.15  # K
