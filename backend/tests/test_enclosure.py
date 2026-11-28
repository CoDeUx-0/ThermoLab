"""Enclosure model: geometry, validation, analytical checks and solver consistency."""

import copy

import pytest

from thermolab.demo import demo_project
from thermolab.engine import air
from thermolab.engine.enclosure import build, cavity_size, component_faces, validate
from thermolab.engine.runner import run_steady, run_transient
from thermolab.model import (
    Component, ConvectionSetting, Enclosure, Environment, FaceBoundary, Fan, Project, Vec3, FACES,
)

MM = 1e-3
T_AMB = 298.15


def simple_project(**kw) -> Project:
    p = Project(
        name="Test",
        enclosure=Enclosure(size_m=Vec3(x=0.2, y=0.15, z=0.1), wall_thickness_m=0.002, material_id="al-6061-t6"),
        environment=Environment(ambient_temperature_k=T_AMB),
        components=[Component(id="c1", name="Block", material_id="al-pure",
                              position_m=Vec3(x=0.08, y=0.06, z=0.03), size_m=Vec3(x=0.02, y=0.02, z=0.01),
                              power_w=5.0)],
    )
    for k, v in kw.items():
        setattr(p, k, v)
    return p


def errors(p):
    return [i for i in validate(p) if i.severity == "error"]


# --- geometry -----------------------------------------------------------------------------

def test_geometry_areas_and_volumes():
    p = simple_project()
    built = build(p)
    g = built.geometry
    assert g["cavity_m"] == pytest.approx((0.196, 0.146, 0.096))
    assert g["shell_volume_m3"] == pytest.approx(0.2 * 0.15 * 0.1 - 0.196 * 0.146 * 0.096)
    assert g["air_volume_m3"] == pytest.approx(0.196 * 0.146 * 0.096 - 0.02 * 0.02 * 0.01)
    assert g["faces"]["top"]["outer_area_m2"] == pytest.approx(0.2 * 0.15)
    assert g["faces"]["left"]["inner_area_m2"] == pytest.approx(0.146 * 0.096)
    # wall capacitance distributes exactly the shell volume
    wm = built.materials["al-6061-t6"]
    total_c = sum(n.capacitance_j_k for n in built.network.nodes.values() if n.kind.startswith("wall"))
    assert total_c == pytest.approx(wm.density_kg_m3 * wm.specific_heat_j_kgk * g["shell_volume_m3"])


def test_component_exposure_accounts_for_contact():
    p = demo_project()
    cav = cavity_size(p)
    cpu = next(c for c in p.components if c.id == "cpu")
    pcb = next(c for c in p.components if c.id == "pcb")
    cpu_faces = {f["face"]: f for f in component_faces(cpu, p.components, cav)}
    pcb_faces = {f["face"]: f for f in component_faces(pcb, p.components, cav)}
    assert cpu_faces["bottom"]["exposed_area_m2"] == 0.0
    covered = 35 * 35 + 12 * 12  # CPU and VRM footprints, mm^2
    assert pcb_faces["top"]["exposed_area_m2"] == pytest.approx((180 * 130 - covered) * 1e-6)


# --- validation ---------------------------------------------------------------------------

def test_validation_catches_invalid_inputs():
    p = simple_project()
    p.components[0].power_w = -1
    assert any(e.code == "invalid_power" for e in errors(p))

    p = simple_project()
    p.components[0].position_m.x = 0.19  # extends outside cavity
    assert any(e.code == "outside_enclosure" for e in errors(p))

    p = simple_project()
    p.components.append(Component(id="c2", name="Other", material_id="al-pure", position_m=Vec3(x=0.085, y=0.065, z=0.035),
                                   size_m=Vec3(x=0.02, y=0.02, z=0.01), power_w=1))
    assert any(e.code == "overlap" for e in errors(p))

    p = simple_project()
    p.enclosure.wall_thickness_m = 0.06
    assert any(e.code == "invalid_geometry" for e in errors(p))

    p = simple_project()
    p.enclosure.material_id = "unobtainium"
    assert any(e.code == "unknown_material" for e in errors(p))

    p = simple_project()
    p.environment.internal_convection = ConvectionSetting(mode="manual", h_manual_w_m2k=None)
    assert any(e.code == "missing_h" for e in errors(p))

    p = simple_project()
    p.enclosure.faces = {f: FaceBoundary(type="adiabatic") for f in FACES}
    assert any(e.code == "no_heat_path" for e in errors(p))

    p = simple_project()
    p.enclosure.faces["top"] = FaceBoundary(type="fixed_temperature")
    assert any(e.code == "missing_boundary" for e in errors(p))


def test_failed_validation_reports_no_results():
    p = simple_project()
    p.components[0].power_w = -1
    r = run_steady(p)
    assert r["status"] == "failed"
    assert "components" not in r and "nodes" not in r


def test_junction_limit_without_rjc_is_not_evaluated():
    p = simple_project()
    p.components[0].temperature_limit_k = 400
    p.components[0].limit_basis = "junction"
    r = run_steady(p)
    assert r["status"] == "converged"
    assert r["components"][0]["status"] == "not_evaluated"
    assert any(i["code"] == "junction_limit_unevaluable" for i in r["issues"])


# --- analytical checks on the enclosure model ------------------------------------------

def test_ventilation_only_air_temperature_is_exact():
    """Adiabatic walls + fan: all heat leaves with the air, so T_air = T_in + Q / (rho cp V)."""
    p = simple_project()
    p.enclosure.faces = {f: FaceBoundary(type="adiabatic") for f in FACES}
    p.environment.internal_convection = ConvectionSetting(mode="manual", h_manual_w_m2k=10.0)
    V = 0.002
    p.fans = [Fan(id="f", name="Fan", operating_airflow_m3_s=V)]
    r = run_steady(p)
    assert r["status"] == "converged"
    rho = air.density(T_AMB)
    T_air = T_AMB + 5.0 / (rho * air.CP_AIR * V)
    assert r["summary"]["air_temperature_k"] == pytest.approx(T_air, abs=1e-9)
    # component only exchanges heat with air: T_c = T_air + Q / (h A_exposed)
    A = 2 * (0.02 * 0.02 + 2 * 0.02 * 0.01)
    assert r["components"][0]["case_temperature_k"] == pytest.approx(T_air + 5.0 / (10.0 * A), abs=1e-9)


def test_junction_temperature_is_case_plus_power_times_rjc():
    p = simple_project()
    p.components[0].junction_to_case_k_w = 1.7
    r = run_steady(p)
    c = r["components"][0]
    assert c["junction_temperature_k"] - c["case_temperature_k"] == pytest.approx(5.0 * 1.7, abs=1e-6)


def test_manual_h_linear_model_bounds():
    """Linear model (manual h, no radiation): solved in one step; the air temperature rise lies
    between the all-walls-parallel bound and the single-path series estimate."""
    p = simple_project()
    p.environment.radiation_enabled = False
    p.environment.internal_convection = ConvectionSetting(mode="manual", h_manual_w_m2k=5.0)
    p.environment.external_convection = ConvectionSetting(mode="manual", h_manual_w_m2k=8.0)
    r = run_steady(p)
    assert r["solver"]["nonlinear"] is False and r["solver"]["iterations"] == 1
    g = r["geometry"]["faces"]
    A_in = sum(f["inner_area_m2"] for f in g.values())
    A_out = sum(f["outer_area_m2"] for f in g.values())
    rise = r["summary"]["air_temperature_k"] - T_AMB
    # Lower bound: conduction through walls ignored (perfect), all faces in parallel
    lower = 5.0 * (1 / (5.0 * A_in) + 1 / (8.0 * A_out))
    assert rise >= lower - 1e-9
    assert rise <= lower * 1.05  # aluminium walls add < 5 %


def test_energy_conservation_demo():
    r = run_steady(demo_project())
    assert r["status"] == "converged"
    s = r["summary"]
    assert s["total_heat_w"] == pytest.approx(12 + 2.5 + 6 + 0.5)
    assert s["heat_removed_w"] == pytest.approx(s["total_heat_w"], rel=1e-6)
    assert sum(h["heat_w"] for h in r["heat_removal"]) == pytest.approx(s["total_heat_w"], rel=1e-6)


def test_more_airflow_lowers_temperatures():
    base = run_steady(demo_project())
    p = demo_project()
    p.fans[0].operating_airflow_m3_s *= 2
    more = run_steady(p)
    for a, b in zip(base["components"], more["components"]):
        assert b["case_temperature_k"] < a["case_temperature_k"]


def test_anodised_enclosure_radiates_more():
    base = run_steady(demo_project())
    p = demo_project()
    p.enclosure.material_id = "al-6061-anodised"
    anod = run_steady(p)
    rad = lambda r: sum(h["heat_w"] for h in r["heat_removal"] if h["mechanism"] == "Radiation")
    assert rad(anod) > 3 * rad(base)
    assert anod["summary"]["air_temperature_k"] < base["summary"]["air_temperature_k"]


def test_transient_approaches_steady_state():
    p = demo_project()
    p.transient.power_schedules = {}
    p.transient.duration_s = 60000.0
    p.transient.time_step_s = 20.0
    steady = run_steady(p)
    tr = run_transient(p)
    assert tr["status"] == "converged"
    for c in steady["components"]:
        s = next(s for s in tr["series"] if s["component_id"] == c["id"] and s["role"] == "case")
        assert s["final_k"] == pytest.approx(c["case_temperature_k"], abs=0.05)


def test_fixed_temperature_face_removes_heat_by_conduction():
    p = simple_project()
    p.enclosure.faces["bottom"] = FaceBoundary(type="fixed_temperature", temperature_k=T_AMB - 10)
    r = run_steady(p)
    assert r["status"] == "converged"
    cond = sum(h["heat_w"] for h in r["heat_removal"] if h["mechanism"].startswith("Conduction"))
    assert cond > 0
    assert sum(h["heat_w"] for h in r["heat_removal"]) == pytest.approx(5.0, rel=1e-6)
