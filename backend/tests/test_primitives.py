"""Unit tests for fundamental relationships and air properties."""

import math

import pytest

from thermolab.engine import air, correlations as corr
from thermolab.engine import heat_transfer as ht
from thermolab.engine.constants import SIGMA


def test_fourier_and_conduction_resistance():
    # 10 mm aluminium plate, 0.01 m^2, 5 K across it: Q = k A dT / L
    k, A, L, dT = 237.0, 0.01, 0.01, 5.0
    assert ht.fourier_heat_rate(k, A, -dT / L) == pytest.approx(k * A * dT / L)
    R = ht.conduction_resistance(L, k, A)
    assert R == pytest.approx(L / (k * A))
    assert dT / R == pytest.approx(ht.fourier_heat_rate(k, A, -dT / L))


def test_series_parallel():
    assert ht.series_resistance([1.0, 2.0, 3.5]) == pytest.approx(6.5)
    assert ht.parallel_resistance([2.0, 2.0]) == pytest.approx(1.0)
    assert ht.parallel_resistance([1.0, 2.0, 4.0]) == pytest.approx(1 / (1 + 0.5 + 0.25))


def test_newton_cooling():
    assert ht.newton_cooling(10.0, 0.2, 350.0, 300.0) == pytest.approx(100.0)
    assert ht.convection_resistance(10.0, 0.2) == pytest.approx(0.5)


def test_radiation_and_secant_conductance_are_consistent():
    eps, A, Ts, Tsur = 0.8, 0.5, 360.0, 295.0
    Q = ht.radiation_heat_rate(eps, A, Ts, Tsur)
    assert Q == pytest.approx(eps * SIGMA * A * (Ts**4 - Tsur**4))
    assert ht.radiation_conductance(eps, A, Ts, Tsur) * (Ts - Tsur) == pytest.approx(Q, rel=1e-12)


def test_airflow_and_capacitance():
    assert ht.airflow_heat_removal(1.2, 1007.0, 0.01, 10.0) == pytest.approx(120.84)
    assert ht.thermal_capacitance(2700.0, 896.0, 1e-4) == pytest.approx(241.92)


@pytest.mark.parametrize("fn,args", [
    (ht.conduction_resistance, (0.0, 1.0, 1.0)),
    (ht.conduction_resistance, (0.01, -5.0, 1.0)),
    (ht.convection_resistance, (0.0, 1.0)),
    (ht.radiation_heat_rate, (1.2, 1.0, 300.0, 300.0)),
    (ht.radiation_heat_rate, (0.5, 1.0, -10.0, 300.0)),
    (ht.thermal_capacitance, (0.0, 1.0, 1.0)),
    (ht.airflow_heat_removal, (1.2, 1007.0, -0.01, 10.0)),
    (ht.parallel_resistance, ([1.0, 0.0],)),
])
def test_invalid_inputs_raise(fn, args):
    with pytest.raises(ValueError):
        fn(*args)


def test_air_properties_match_incropera_table_a4_at_300k():
    p = air.properties(300.0)
    # Density: ideal gas at 101.325 kPa gives 1.1766 kg/m^3, matching NIST/Lemmon (1.177). Incropera's
    # tabulated 1.1614 is ~1.3 % lower, so density (and nu = mu/rho) are checked against the ideal-gas value.
    assert p.rho == pytest.approx(1.177, rel=2e-3)
    assert p.mu == pytest.approx(184.6e-7, rel=1e-2)
    assert p.k == pytest.approx(26.3e-3, rel=1e-2)
    assert p.pr == pytest.approx(0.707, rel=1e-2)
    assert p.nu == pytest.approx(184.6e-7 / 1.177, rel=1e-2)


def test_air_properties_350k():
    p = air.properties(350.0)
    assert p.k == pytest.approx(30.0e-3, rel=1.5e-2)
    assert p.mu == pytest.approx(208.2e-7, rel=1.5e-2)


def test_churchill_chu_formula():
    Ts, Tinf, L = 340.0, 300.0, 0.1
    est = corr.natural_vertical_plate(Ts, Tinf, L)
    pr = air.properties(320.0).pr
    ra = est.ra
    assert ra < 1e9 and "9.27" in est.reference  # laminar form
    nu = 0.68 + 0.670 * ra**0.25 / (1 + (0.492 / pr) ** (9 / 16)) ** (4 / 9)
    assert est.nu == pytest.approx(nu)
    assert est.h == pytest.approx(nu * air.conductivity(320.0) / L)
    # Typical natural convection in air: a few W/m^2K
    assert 3 < est.h < 8
    # Above Ra = 1e9 the full-range form (Eq. 9.26) is used
    big = corr.natural_vertical_plate(340.0, 300.0, 3.0)
    assert big.ra > 1e9 and "9.26" in big.reference
    nu26 = (0.825 + 0.387 * big.ra ** (1 / 6) / (1 + (0.492 / pr) ** (9 / 16)) ** (8 / 27)) ** 2
    assert big.nu == pytest.approx(nu26)


def test_horizontal_plate_regimes():
    hot_up = corr.natural_horizontal_plate(340.0, 300.0, 0.05, surface_faces_up=True)
    hot_down = corr.natural_horizontal_plate(340.0, 300.0, 0.05, surface_faces_up=False)
    cold_down = corr.natural_horizontal_plate(280.0, 300.0, 0.05, surface_faces_up=False)
    assert "0.54" in hot_up.correlation
    assert "0.52" in hot_down.correlation
    assert "0.54" in cold_down.correlation  # cold surface facing down is the 'enhanced' configuration
    assert hot_up.h > hot_down.h


def test_forced_flat_plate_laminar_and_mixed():
    lam = corr.forced_flat_plate(320.0, 300.0, 2.0, 0.2)
    assert lam.re < 5e5 and "laminar" in lam.correlation
    pr = air.properties(310.0).pr
    assert lam.nu == pytest.approx(0.664 * lam.re**0.5 * pr ** (1 / 3))
    turb = corr.forced_flat_plate(320.0, 300.0, 30.0, 1.0)
    assert turb.re > 5e5 and "mixed" in turb.correlation
    assert turb.nu == pytest.approx((0.037 * turb.re**0.8 - 871) * pr ** (1 / 3))


def test_mixed_convection_bounds():
    n = corr.natural_vertical_plate(330.0, 300.0, 0.1)
    f = corr.forced_flat_plate(330.0, 300.0, 1.0, 0.1)
    m = corr.mixed(n, f)
    assert max(n.h, f.h) <= m.h <= n.h + f.h
    assert m.h == pytest.approx((n.h**3 + f.h**3) ** (1 / 3))


def test_out_of_range_is_flagged_not_hidden():
    est = corr.natural_horizontal_plate(310.0, 300.0, 0.002, surface_faces_up=True)
    assert est.ra < 1e4
    assert est.valid is False and est.notes
