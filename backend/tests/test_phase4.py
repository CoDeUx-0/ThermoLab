"""Phase 4: heat sinks, fin-channel correlations, fan curves / flow path, vents, heat pipes."""

import math

import pytest

from thermolab import materials as matlib
from thermolab.engine import air, airflow as af, correlations as corr, heatsink as hsm
from thermolab.engine.constants import G0
from thermolab.engine.enclosure import validate
from thermolab.engine.properties import conductivity_at
from thermolab.engine.runner import airflow_analysis, run_steady
from thermolab.model import (
    Component, Connection, ConvectionSetting, FaceBoundary, Fan, FanCurvePoint, HeatPipeModel, HeatSink,
    HeatSinkInterface, Project, Vec3, Vent, FACES,
)

from test_enclosure import T_AMB, simple_project, errors

MM = 1e-3


# --- fin-channel correlations -------------------------------------------------------------

def test_bar_cohen_rohsenow_asymptotes():
    # Narrow, tall channel: fully developed limit Nu_S -> Ra_S (S/L) / 24
    e = corr.natural_fin_channel(350.0, 300.0, 1 * MM, 1.0)
    x = e.ra * 1 * MM / 1.0
    assert x < 0.05
    assert e.nu == pytest.approx(x / 24, rel=1e-3)
    # Wide, short channel: isolated-plate limit Nu_S -> 2.87^-1/2 (Ra_S S/L)^1/4  (≈ 0.59, Incropera 9.45)
    e = corr.natural_fin_channel(350.0, 300.0, 50 * MM, 50 * MM)
    x = e.ra * 50 * MM / (50 * MM)
    assert x > 1e5
    assert e.nu == pytest.approx(2.87**-0.5 * x**0.25, rel=2e-3)
    assert e.h == pytest.approx(e.nu * air.properties(325.0).k / (50 * MM), rel=1e-9)


def test_optimum_spacing_formula():
    L, Ts, Tinf = 0.1, 350.0, 300.0
    s_opt = corr.optimum_plate_spacing(Ts, Tinf, L)
    ra_s = corr.natural_fin_channel(Ts, Tinf, s_opt, L).ra
    # Incropera Eq. 9.47: S_opt = 2.71 (Ra_S / (S^3 L))^-1/4
    assert s_opt == pytest.approx(2.71 * (ra_s / (s_opt**3 * L)) ** -0.25, rel=1e-6)
    assert 3 * MM < s_opt < 15 * MM  # physically typical for air, 10 cm fins


def test_teertstra_limits():
    pr = air.properties(325.0).pr
    nu = air.properties(325.0).nu
    S, L = 2 * MM, 0.1
    # fully developed: Nu -> Re* Pr / 2
    u = 0.01 * nu * L / S**2  # Re* = 0.01
    e = corr.forced_fin_channel(350.0, 300.0, u, S, L)
    assert e.re == pytest.approx(0.01, rel=1e-9)
    assert e.nu == pytest.approx(0.01 * pr / 2, rel=1e-4)
    assert not e.valid and any("outside correlation range" in n for n in e.notes)
    # developing flow: Nu -> 0.664 sqrt(Re*) Pr^1/3 sqrt(1 + 3.65/sqrt(Re*))
    u = 1e4 * nu * L / S**2
    e = corr.forced_fin_channel(350.0, 300.0, u, S, L)
    assert e.nu == pytest.approx(0.664 * 100 * pr ** (1 / 3) * math.sqrt(1 + 3.65 / 100), rel=1e-4)
    # within range
    assert corr.forced_fin_channel(350.0, 300.0, 1.0, 3 * MM, 50 * MM).valid


# --- fins and spreading -------------------------------------------------------------------

def test_fin_efficiency_and_array_geometry():
    fa = hsm.FinArray(length_m=0.05, width_m=0.05, base_thickness_m=4 * MM, fin_count=12, fin_height_m=20 * MM,
                      fin_thickness_m=1 * MM)
    assert fa.spacing_m == pytest.approx((0.05 - 12e-3) / 11)
    assert fa.total_area_m2 == pytest.approx(12 * 2 * 0.05 * 20.5e-3 + 0.05 * 0.05 - 12 * 1e-3 * 0.05)
    h, k = 25.0, 167.0
    eta, m = hsm.fin_efficiency(h, k, 1 * MM, fa.corrected_height_m)
    assert m == pytest.approx(math.sqrt(2 * h / (k * 1e-3)))
    assert eta == pytest.approx(math.tanh(m * 20.5e-3) / (m * 20.5e-3))
    assert hsm.fin_efficiency(1e-9, k, 1e-3, 0.02)[0] == pytest.approx(1.0, abs=1e-6)
    # long, thin, low-k fin: eta -> 1 / (m Lc)
    eta, m = hsm.fin_efficiency(100.0, 1.0, 1 * MM, 0.1)
    assert eta == pytest.approx(1 / (m * 0.1), rel=1e-6)
    eta_o = hsm.overall_efficiency(fa, 0.5)
    assert eta_o == pytest.approx(1 - 12 * fa.fin_area_m2 / fa.total_area_m2 * 0.5)
    assert hsm.validate_array(hsm.FinArray(0.05, 0.01, 1e-3, 12, 0.01, 1e-3))  # fins do not fit


def test_spreading_resistance_limits():
    k = 200.0
    # source covering the plate: no spreading, only 1-D conduction
    sp = hsm.spreading_resistance(1e-3, 1e-3, 3 * MM, k, 50.0)
    assert sp.r_spreading_k_w == 0.0 and sp.r_1d_k_w == pytest.approx(3e-3 / (k * 1e-3))
    # small source on a thick plate approaches the half-space isoflux-disk value 8/(3 pi^2 k a) within 5 %
    a = 1 * MM
    b = 100 * a
    sp = hsm.spreading_resistance(math.pi * a**2, math.pi * b**2, 10 * b, k, 10.0)
    assert sp.r_spreading_k_w == pytest.approx(8 / (3 * math.pi**2 * k * a), rel=0.05)
    # spreading falls as the base gets thicker (for well-cooled plates)
    thin = hsm.spreading_resistance(1e-4, 2.5e-3, 1 * MM, k, 500.0).r_spreading_k_w
    thick = hsm.spreading_resistance(1e-4, 2.5e-3, 6 * MM, k, 500.0).r_spreading_k_w
    assert thick < thin


# --- fan curve / flow path -----------------------------------------------------------------

def _linear_q(p0, qf, c):
    a = p0 / qf
    return (-a + math.sqrt(a * a + 4 * c * p0)) / (2 * c)


def test_operating_point_linear_curve_matches_analytic():
    p0, qf, c = 30.0, 4e-3, 2e6
    fan = af.FanCurve.from_points([(0.0, p0), (qf, 0.0)])
    op = af.operating_point({"f": fan}, {}, c)
    q = _linear_q(p0, qf, c)
    assert op.total_flow_m3_s == pytest.approx(q, rel=1e-8)
    assert op.pressure_pa == pytest.approx(c * q * q, rel=1e-8)
    assert op.total_flow_m3_s < qf  # installed flow below free-air flow (spec 5.5)
    # two identical fans in parallel: combined curve p0 (1 - Q / 2qf)
    op2 = af.operating_point({"a": fan, "b": fan}, {}, c)
    assert op2.total_flow_m3_s == pytest.approx(_linear_q(p0, 2 * qf, c), rel=1e-8)
    assert op2.fan_flows_m3_s["a"] == pytest.approx(op2.total_flow_m3_s / 2)
    # density scaling of pressure: rho / rho_ref = 0.8 -> p0 scales
    op3 = af.operating_point({"f": af.FanCurve.from_points([(0.0, p0), (qf, 0.0)], 0.8)}, {}, c)
    assert op3.total_flow_m3_s == pytest.approx(_linear_q(0.8 * p0, qf, c), rel=1e-8)


def test_system_coefficient_and_stall_flag():
    rho, a = 1.2, 5e-4
    assert af.system_coefficient(rho, a, 0.0) == pytest.approx(rho / (2 * a * a))
    assert af.system_coefficient(rho, a, 1e5) == pytest.approx(rho / (2 * a * a) + 1e5)
    fan = af.FanCurve.from_points([(0.0, 20.0), (5e-3, 0.0)])
    op = af.operating_point({"f": fan}, {}, 1e9)  # nearly blocked
    assert op.stalled == ["f"] and op.total_flow_m3_s < 0.25 * 5e-3
    assert af.validate_curve([(0, 10), (1e-3, 12)])  # pressure rising with flow is rejected
    assert af.validate_curve([(0, 10)])


def test_stack_flow_formula():
    q = af.stack_flow(1e-3, 2e-3, 0.1, 330.0, 300.0)
    a_star = 1 / math.sqrt(1 / 1e-6 + 1 / 4e-6)
    assert q == pytest.approx(a_star * math.sqrt(2 * G0 * 0.1 * 30 / 330), rel=1e-12)
    assert af.stack_flow(1e-3, 2e-3, 0.1, 300.0, 310.0) == 0.0


def _vented(p: Project):
    p.vents = [Vent(id="lo", name="Low", face="left", center_m=Vec3(x=0, y=0.07, z=0.01), width_m=0.04, height_m=0.01),
               Vent(id="hi", name="High", face="right", center_m=Vec3(x=0, y=0.07, z=0.085), width_m=0.04, height_m=0.01)]
    return p


def test_vents_only_stack_energy_balance():
    """Adiabatic walls + two vents, no fan: all heat leaves by stack flow; check T_air against the formula."""
    p = _vented(simple_project())
    p.enclosure.faces = {f: FaceBoundary(type="adiabatic") for f in FACES}
    p.environment.internal_convection = ConvectionSetting(mode="manual", h_manual_w_m2k=10.0)
    r = run_steady(p)
    assert r["status"] == "converged", r.get("issues")
    Ta = r["summary"]["air_temperature_k"]
    a_eff = 0.61 * 0.04 * 0.01  # Cd phi A
    a_star = a_eff / math.sqrt(2)
    H = 0.085 - 0.01
    q = a_star * math.sqrt(2 * G0 * H * (Ta - T_AMB) / Ta)
    assert air.density(T_AMB) * air.CP_AIR * q * (Ta - T_AMB) == pytest.approx(5.0, rel=1e-6)
    assert any(x["mechanism"] == "Natural ventilation" for x in r["heat_removal"])


def test_curve_fan_requires_flow_path_and_reports_operating_point():
    p = simple_project()
    p.fans = [Fan(id="f", name="Fan", airflow_mode="curve",
                  curve=[FanCurvePoint(flow_m3_s=0.0, pressure_pa=30.0), FanCurvePoint(flow_m3_s=4e-3, pressure_pa=0.0)])]
    assert any(e.code == "no_flow_path" for e in errors(p))
    _vented(p)
    assert not errors(p)
    a = airflow_analysis(p)
    rho = air.density(T_AMB)
    c = rho / (2 * (2 * 0.61 * 0.04 * 0.01) ** 2)
    assert a["system_coefficient_pa_s2_m6"] == pytest.approx(c)
    assert a["total_flow_m3_s"] == pytest.approx(_linear_q(30.0 * rho / 1.2, 4e-3, c), rel=1e-8)
    r = run_steady(p)
    assert r["status"] == "converged"
    vent = next(e for e in r["network"]["edges"] if e["id"] == "vent") if "network" in r else None
    if vent:
        assert vent["calc"]["inputs"]["airflow_m3_s"] == pytest.approx(a["total_flow_m3_s"])
    assert r["airflow"]["total_flow_m3_s"] == pytest.approx(a["total_flow_m3_s"])


# --- heat sinks in the enclosure network -----------------------------------------------------

def test_heat_sink_network_matches_hand_calculation():
    """Adiabatic walls, fixed fan flow, manual internal h: T_air is exact and the component sees two parallel
    paths to the air: its own exposed faces, and mount (contact + base + spreading) in series with eta_o h A_t."""
    h, Q, V = 10.0, 5.0, 0.002
    p = simple_project()
    p.enclosure.faces = {f: FaceBoundary(type="adiabatic") for f in FACES}
    p.environment.internal_convection = ConvectionSetting(mode="manual", h_manual_w_m2k=h)
    p.fans = [Fan(id="f", name="Fan", operating_airflow_m3_s=V)]
    p.heat_sinks = [HeatSink(id="hs", name="Sink", mount="component:c1", material_id="al-6061-t6", length_m=0.03,
                             width_m=0.03, base_thickness_m=3 * MM, fin_count=6, fin_height_m=10 * MM,
                             fin_thickness_m=1 * MM, fin_direction="x",
                             interface=HeatSinkInterface(material_id=None, thickness_m=0.0, contact_resistance_m2k_w=1e-4))]
    assert not errors(p)
    r = run_steady(p)
    assert r["status"] == "converged", r.get("issues")
    T_air = T_AMB + Q / (air.density(T_AMB) * air.CP_AIR * V)
    assert r["summary"]["air_temperature_k"] == pytest.approx(T_air, abs=1e-9)
    s = r["heat_sinks"][0]
    fa = hsm.FinArray(0.03, 0.03, 3 * MM, 6, 10 * MM, 1 * MM)
    k = conductivity_at(matlib.LIBRARY_BY_ID["al-6061-t6"], s["base_temperature_k"])[0]
    eta_f, _ = hsm.fin_efficiency(h, k, 1 * MM, fa.corrected_height_m)
    G_conv = hsm.overall_efficiency(fa, eta_f) * h * fa.total_area_m2
    a_c = 0.02 * 0.02  # sink 30 x 30 covers the 20 x 20 component top
    sp = hsm.spreading_resistance(a_c, fa.footprint_m2, 3 * MM, k, G_conv / fa.footprint_m2)
    R_sink = 1e-4 / a_c + sp.total_k_w + 1 / G_conv
    A_exp = 2 * (0.02 * 0.02 + 2 * 0.02 * 0.01) - a_c
    T_c = T_air + Q / (h * A_exp + 1 / R_sink)
    assert r["components"][0]["case_temperature_k"] == pytest.approx(T_c, abs=2e-4)
    assert s["heat_w"] == pytest.approx((T_c - T_air) / R_sink, rel=1e-3)
    assert s["R_spreading_k_w"] == pytest.approx(sp.r_spreading_k_w, rel=1e-3)
    # adding the sink lowers the component temperature
    p.heat_sinks = []
    assert run_steady(p)["components"][0]["case_temperature_k"] > T_c


def test_heat_sink_validation():
    p = simple_project()
    base = dict(id="hs", name="Sink", material_id="al-6061-t6", length_m=0.03, width_m=0.03, base_thickness_m=3 * MM,
                fin_count=6, fin_height_m=10 * MM, fin_thickness_m=1 * MM)
    p.heat_sinks = [HeatSink(mount="component:c1", fin_direction="z", **base)]
    assert any(e.code == "invalid_heat_sink" for e in errors(p))
    p.heat_sinks = [HeatSink(mount="component:nope", fin_direction="x", **base)]
    assert any(e.code == "invalid_reference" for e in errors(p))
    p.heat_sinks = [HeatSink(mount="wall:top", fin_direction="z", **base)]  # normal to the top face
    assert any(e.code == "invalid_heat_sink" for e in errors(p))
    p.heat_sinks = [HeatSink(mount="wall:right", fin_direction="z", center_m=Vec3(x=0, y=0.07, z=0.04), **base)]
    assert not errors(p)
    p.heat_sinks = [HeatSink(mount="component:c1", fin_direction="x", **{**base, "fin_height_m": 0.2})]
    assert any(e.code == "outside_enclosure" for e in errors(p))


def test_wall_heat_sink_increases_heat_rejection():
    p = simple_project()
    p.connections = [Connection(id="cw", name="To wall", a="component:c1", b="wall:right",
                                model={"type": "resistance", "resistance_k_w": 1.0})]
    t0 = run_steady(p)["components"][0]["case_temperature_k"]
    p.heat_sinks = [HeatSink(id="hs", name="Ext", mount="wall:right", material_id="al-6061-anodised", length_m=0.06,
                             width_m=0.06, base_thickness_m=3 * MM, fin_count=6, fin_height_m=15 * MM,
                             fin_thickness_m=1.5 * MM, fin_direction="z", center_m=Vec3(x=0, y=0.07, z=0.05))]
    r = run_steady(p)
    assert r["status"] == "converged"
    assert r["components"][0]["case_temperature_k"] < t0
    assert r["summary"]["energy_balance_error"] < 1e-6
    s = r["heat_sinks"][0]
    assert s["regime"] == "natural" and s["radiation_w"] > 0


# --- heat pipes, schema --------------------------------------------------------------------

def test_heat_pipe_capacity_warning():
    p = simple_project()
    p.connections = [Connection(id="hp", name="Heat pipe", a="component:c1", b="wall:right",
                                model=HeatPipeModel(resistance_k_w=0.5, max_heat_w=2.0))]
    r = run_steady(p)
    assert r["status"] == "converged"
    assert any(i["code"] == "heat_pipe_capacity" for i in r["issues"])
    p.connections[0].model = HeatPipeModel(resistance_k_w=0.5, max_heat_w=50.0)
    assert not any(i["code"] == "heat_pipe_capacity" for i in run_steady(p)["issues"])
    p.connections[0].model = HeatPipeModel(resistance_k_w=0.5)
    assert any(i.code == "heat_pipe_no_qmax" for i in validate(p))


def test_schema_v1_documents_upgrade():
    doc = simple_project().model_dump(mode="json")
    doc["schema_version"] = 1
    for k in ("vents", "heat_sinks", "airflow"):
        doc.pop(k)
    doc["fans"] = [{"id": "f", "name": "Fan", "operating_airflow_m3_s": 0.002}]
    p = Project.model_validate(doc)
    assert p.schema_version == 2 and p.vents == [] and p.heat_sinks == []
    assert p.fans[0].airflow_mode == "manual" and p.fans[0].operating_airflow_m3_s == 0.002
