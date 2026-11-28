"""Enclosure airflow: fan characteristics, flow-path resistance, operating point and
buoyancy-driven (stack) ventilation. Pure functions; no network or project dependencies.

Flow-path model
    Vent openings act as orifices: dp = (rho / 2) (Q / A_eff)^2,  A_eff = sum(Cd * phi * A)
    (all vents treated as one parallel opening set in series with the fan), plus an optional
    user-specified quadratic loss  dp = K Q^2  for everything else (filters, internal ducting).
    System curve: dp_sys(Q) = (rho / (2 A_eff^2) + K) Q^2.

Fan model
    Static-pressure curve p(Q) from datasheet points (linearly interpolated), measured at a
    reference density; pressure is scaled by rho / rho_ref (fan laws at constant speed).
    Fans with curves operate in parallel (common pressure rise, flows add). Fans in manual
    mode are fixed-flow sources whose flow also passes through the flow path.
    The operating point solves dp_sys(Q_total) = p for the common pressure p (Brent's method).

Stack ventilation (no fan flow)
    Buoyancy pressure  dp = rho g H (T_in - T_out) / T_in  through inlet (lower) and outlet
    (upper) openings in series:  Q = A* sqrt(2 g H (T_in - T_out) / T_in),
    1 / A*^2 = 1 / A_in^2 + 1 / A_out^2   (orifice equation; ASHRAE Handbook—Fundamentals,
    Ventilation and Infiltration chapter, stack effect).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from scipy.optimize import brentq

from .constants import G0

STALL_FRACTION = 0.25  # operating below this fraction of free-air flow is flagged (typical stall region)


@dataclass(frozen=True)
class FanCurve:
    points: tuple[tuple[float, float], ...]  # (flow m3/s, static pressure Pa), sorted by flow
    density_ratio: float = 1.0  # rho / rho_ref

    @staticmethod
    def from_points(pts: list[tuple[float, float]], density_ratio: float = 1.0) -> "FanCurve":
        return FanCurve(tuple(sorted(pts)), density_ratio)

    @property
    def free_air_flow(self) -> float:
        return self.points[-1][0]

    @property
    def shutoff_pressure(self) -> float:
        return self.points[0][1] * self.density_ratio

    def pressure(self, q: float) -> float:
        pts = self.points
        if q <= pts[0][0]:
            return pts[0][1] * self.density_ratio
        if q >= pts[-1][0]:
            return pts[-1][1] * self.density_ratio
        for (q0, p0), (q1, p1) in zip(pts, pts[1:]):
            if q <= q1:
                return (p0 + (p1 - p0) * (q - q0) / (q1 - q0)) * self.density_ratio
        return pts[-1][1] * self.density_ratio

    def flow_at(self, p: float) -> float:
        """Inverse of the (monotonically decreasing) curve; 0 above shut-off (no reverse flow modelled)."""
        pts = [(q, pp * self.density_ratio) for q, pp in self.points]
        if p >= pts[0][1]:
            return pts[0][0] if p == pts[0][1] else 0.0
        if p <= pts[-1][1]:
            return pts[-1][0]
        for (q0, p0), (q1, p1) in zip(pts, pts[1:]):
            if p1 <= p <= p0:
                return q0 + (q1 - q0) * (p0 - p) / (p0 - p1) if p0 != p1 else q1
        return 0.0


def validate_curve(pts: list[tuple[float, float]]) -> list[str]:
    errs = []
    if len(pts) < 2:
        return ["a fan curve needs at least two points"]
    s = sorted(pts)
    if any(q < 0 or p < 0 for q, p in s):
        errs.append("flow and pressure must be non-negative")
    if len({q for q, _ in s}) != len(s):
        errs.append("flow values must be distinct")
    if any(p1 > p0 for (_, p0), (_, p1) in zip(s, s[1:])):
        errs.append("static pressure must not increase with flow")
    if s[0][1] <= 0:
        errs.append("shut-off pressure (pressure at the lowest flow) must be positive")
    return errs


def system_coefficient(rho: float, vent_effective_area_m2: float, extra_k: float) -> float:
    """Return C in dp = C Q^2 (Pa / (m3/s)^2)."""
    c = extra_k
    if vent_effective_area_m2 > 0:
        c += rho / (2 * vent_effective_area_m2**2)
    return c


@dataclass
class OperatingPoint:
    total_flow_m3_s: float
    pressure_pa: float
    fan_flows_m3_s: dict[str, float]
    system_coefficient: float
    notes: list[str] = field(default_factory=list)
    stalled: list[str] = field(default_factory=list)


def operating_point(curves: dict[str, FanCurve], fixed_flows: dict[str, float], c_sys: float) -> OperatingPoint:
    """Common-pressure operating point of parallel curve fans plus fixed-flow fans."""
    q_fixed = sum(fixed_flows.values())
    if not curves:
        return OperatingPoint(q_fixed, c_sys * q_fixed**2, dict(fixed_flows), c_sys)
    if c_sys <= 0:
        # No flow resistance at all: every curve fan delivers its free-air flow.
        flows = {k: c.free_air_flow for k, c in curves.items()}
        return OperatingPoint(sum(flows.values()) + q_fixed, 0.0, {**flows, **fixed_flows}, c_sys,
                              notes=["No flow-path resistance defined: fans deliver free-air flow."])

    def resid(p: float) -> float:
        q = sum(c.flow_at(p) for c in curves.values()) + q_fixed
        return c_sys * q**2 - p

    p_hi = max(c.shutoff_pressure for c in curves.values())
    notes: list[str] = []
    if resid(p_hi) >= 0:
        # Even at shut-off the fixed flow alone needs more pressure than the curve fans can give.
        p = p_hi
        notes.append("System resistance exceeds the fans' shut-off pressure; curve fans deliver no flow.")
    else:
        p = brentq(resid, 0.0, p_hi, xtol=1e-9, rtol=1e-12)
    flows = {k: c.flow_at(p) for k, c in curves.items()}
    stalled = [k for k, c in curves.items() if flows[k] < STALL_FRACTION * c.free_air_flow]
    return OperatingPoint(sum(flows.values()) + q_fixed, p, {**flows, **fixed_flows}, c_sys, notes, stalled)


def stack_flow(a_in: float, a_out: float, height: float, t_inside: float, t_outside: float) -> float:
    """Buoyancy-driven flow (m3/s) through lower and upper openings; 0 if inside is not warmer."""
    if a_in <= 0 or a_out <= 0 or height <= 0 or t_inside <= t_outside:
        return 0.0
    a_star = 1 / math.sqrt(1 / a_in**2 + 1 / a_out**2)
    return a_star * math.sqrt(2 * G0 * height * (t_inside - t_outside) / t_inside)
