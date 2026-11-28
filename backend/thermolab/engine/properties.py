"""Material property evaluation, including temperature-dependent conductivity."""

from __future__ import annotations

import bisect

from ..model import Material


def conductivity_at(m: Material, T: float) -> tuple[float, bool]:
    """Return (k, within_table_range). Constant-k materials are always 'in range'.

    Tables are linearly interpolated; outside the table the end value is held and the
    second return value is False so callers can report the extrapolation.
    """
    table = m.conductivity_table
    if not table:
        return m.conductivity_w_mk, True
    temps = [p[0] for p in table]
    ks = [p[1] for p in table]
    if T <= temps[0]:
        return ks[0], T >= temps[0] - 1e-9
    if T >= temps[-1]:
        return ks[-1], T <= temps[-1] + 1e-9
    i = bisect.bisect_right(temps, T)
    t0, t1, k0, k1 = temps[i - 1], temps[i], ks[i - 1], ks[i]
    return k0 + (k1 - k0) * (T - t0) / (t1 - t0), True


def is_temperature_dependent(m: Material) -> bool:
    return bool(m.conductivity_table)
