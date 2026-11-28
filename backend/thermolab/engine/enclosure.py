"""Electronic-enclosure model: validates a :class:`Project` and builds its thermal network.

Node set
    junction:<id>     semiconductor junction (only if R_jc supplied)        — heat source
    component:<id>    lumped component body / case                          — heat source if no junction
    air               well-mixed internal air
    wall:<face>:in    inner surface of each enclosure face
    wall:<face>:out   outer surface of each enclosure face (fixed if face is fixed-temperature)
    ambient           external air (boundary)
    surroundings      radiation surroundings (boundary, when radiation enabled)

Conductors
    junction -> case            1 / R_jc
    component -> air            sum over exposed faces of h_f A_f (natural / mixed)
    air -> wall:in              h A (natural / mixed)
    wall:in -> wall:out         k(T) A_mid / t
    wall lateral (adjacent)     1-D path centroid -> shared edge, each half thickness
    wall:out -> ambient         h A (natural / mixed / manual)
    wall:out -> surroundings    eps sigma A (Ts^2 + Tsur^2)(Ts + Tsur)
    air -> ambient (fans)       rho(T_inlet) cp V_dot (well-mixed outlet); V_dot from the user estimate or
                                the fan-curve / flow-path operating point (engine.airflow)
    air -> ambient (stack)      rho cp V_dot(T_air) through vent openings when no fan moves air
    heat sink mount             interface + base conduction + spreading (engine.heatsink)
    heat sink -> air / ambient  eta_o h A_t (fin-channel correlations), + radiation for wall-mounted sinks
    user connections            1/R, sum(t_i / (k_i A)) + r''/A, or heat pipe (vendor R, Q_max check)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations

from .. import materials as matlib
from ..model import FACES, Component, Material, Project
from . import air, airflow as af, correlations as corr, heatsink as hsm, outline
from .errors import Issue, ModelError
from .heat_transfer import radiation_conductance
from .network import Conductor, Node, ThermalNetwork
from .properties import conductivity_at, is_temperature_dependent

TOL = 1e-9  # m, geometric contact tolerance
AXIS = {"x": 0, "y": 1, "z": 2}
FACE_NORMAL = {"left": 0, "right": 0, "front": 1, "back": 1, "bottom": 2, "top": 2}
FAN_AXIS = FACE_NORMAL  # a fan on face f drives flow along that face's normal axis
FACE_HIGH = {"left": False, "right": True, "front": False, "back": True, "bottom": False, "top": True}


@dataclass
class BuiltModel:
    network: ThermalNetwork
    issues: list[Issue] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    materials: dict[str, Material] = field(default_factory=dict)
    geometry: dict = field(default_factory=dict)
    geometry_airflow: dict = field(default_factory=dict)
    operating: object = None  # callable t -> airflow.OperatingPoint


# --------------------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------------------

def resolve_materials(project: Project) -> dict[str, Material]:
    mats = dict(matlib.LIBRARY_BY_ID)
    for m in project.custom_materials:
        mats[m.id] = m
    return mats


def validate(project: Project) -> list[Issue]:
    issues: list[Issue] = []

    def err(code, msg, path=None, refs=None):
        issues.append(Issue("error", code, msg, path, refs or []))

    def warn(code, msg, path=None, refs=None):
        issues.append(Issue("warning", code, msg, path, refs or []))

    def info(code, msg, path=None, refs=None):
        issues.append(Issue("info", code, msg, path, refs or []))

    mats = resolve_materials(project)
    lib_ids = set(matlib.LIBRARY_BY_ID)
    for i, m in enumerate(project.custom_materials):
        p = f"custom_materials[{i}]"
        if m.id in lib_ids:
            err("material_id_clash", f"Custom material id '{m.id}' clashes with a library material", p)
        for attr, label in (("conductivity_w_mk", "Thermal conductivity"), ("density_kg_m3", "Density"),
                            ("specific_heat_j_kgk", "Specific heat")):
            if not getattr(m, attr) > 0:
                err("invalid_material", f"Material '{m.name}': {label} must be positive", f"{p}.{attr}")
        if m.emissivity is not None and not 0 <= m.emissivity <= 1:
            err("invalid_material", f"Material '{m.name}': emissivity must lie in [0, 1]", f"{p}.emissivity")
        if m.conductivity_table:
            ts = [r[0] for r in m.conductivity_table]
            if ts != sorted(ts) or len(set(ts)) != len(ts) or any(r[1] <= 0 for r in m.conductivity_table):
                err("invalid_material", f"Material '{m.name}': k(T) table must have strictly increasing T and k > 0",
                    f"{p}.conductivity_table")

    def need_material(mid: str, path: str):
        if mid not in mats:
            err("unknown_material", f"Unknown material '{mid}'", path)

    # Enclosure ------------------------------------------------------------------------
    enc = project.enclosure
    s = enc.size_m
    t = enc.wall_thickness_m
    dims_ok = True
    for ax in ("x", "y", "z"):
        if not getattr(s, ax) > 0:
            err("invalid_geometry", f"Enclosure {ax}-dimension must be positive", f"enclosure.size_m.{ax}")
            dims_ok = False
    if not t > 0:
        err("invalid_geometry", "Wall thickness must be positive", "enclosure.wall_thickness_m")
        dims_ok = False
    elif dims_ok and 2 * t >= min(s.x, s.y, s.z):
        err("invalid_geometry", "Wall thickness leaves no internal cavity (2t >= smallest dimension)",
            "enclosure.wall_thickness_m")
        dims_ok = False
    need_material(enc.material_id, "enclosure.material_id")
    if enc.outer_emissivity is not None and not 0 <= enc.outer_emissivity <= 1:
        err("invalid_emissivity", "Outer emissivity must lie in [0, 1]", "enclosure.outer_emissivity")
    for f, fb in enc.faces.items():
        if fb.type == "fixed_temperature" and not (fb.temperature_k and fb.temperature_k > 0):
            err("missing_boundary", f"Face '{f}' is fixed-temperature but has no valid temperature",
                f"enclosure.faces.{f}.temperature_k")
    if all(fb.type == "adiabatic" for fb in enc.faces.values()) and not project.vents and not any(
        fan.enabled and (fan.operating_airflow_m3_s > 0 or fan.airflow_mode == "curve") for fan in project.fans
    ):
        err("no_heat_path", "All enclosure faces are adiabatic and no ventilation is active: "
            "heat has no path out of the system, so no steady state exists.", "enclosure.faces")

    # Environment ----------------------------------------------------------------------
    env = project.environment
    if not env.ambient_temperature_k > 0:
        err("invalid_temperature", "Ambient temperature must be a positive absolute temperature (K)",
            "environment.ambient_temperature_k")
    if env.surroundings_temperature_k is not None and not env.surroundings_temperature_k > 0:
        err("invalid_temperature", "Surroundings temperature must be positive (K)",
            "environment.surroundings_temperature_k")
    if not env.pressure_pa > 0:
        err("invalid_pressure", "Pressure must be positive", "environment.pressure_pa")
    if env.external_air_velocity_m_s < 0:
        err("invalid_velocity", "External air velocity cannot be negative", "environment.external_air_velocity_m_s")
    for key in ("external_convection", "internal_convection"):
        cs = getattr(env, key)
        if cs.mode == "manual" and not (cs.h_manual_w_m2k and cs.h_manual_w_m2k > 0):
            err("missing_h", f"{key.replace('_', ' ').capitalize()} is manual but no positive h is given",
                f"environment.{key}.h_manual_w_m2k")

    # Components -----------------------------------------------------------------------
    cavity = cavity_size(project) if dims_ok else None
    seen: set[str] = set()
    for i, c in enumerate(project.components):
        p = f"components[{i}]"
        if c.id in seen:
            err("duplicate_id", f"Duplicate component id '{c.id}'", f"{p}.id")
        seen.add(c.id)
        need_material(c.material_id, f"{p}.material_id")
        size_ok = True
        for ax in ("x", "y", "z"):
            if not getattr(c.size_m, ax) > 0:
                err("invalid_geometry", f"{c.name}: {ax}-size must be positive", f"{p}.size_m.{ax}", [c.id])
                size_ok = False
        if size_ok:
            for j, msg in outline.validate_cutouts(c):
                err("invalid_cutout", f"{c.name}: {msg}", f"{p}.cutouts[{j}]" if j >= 0 else f"{p}.cutouts", [c.id])
        if c.power_w < 0:
            err("invalid_power", f"{c.name}: heat generation cannot be negative", f"{p}.power_w", [c.id])
        if c.junction_to_case_k_w is not None and not c.junction_to_case_k_w > 0:
            err("invalid_resistance", f"{c.name}: junction-to-case resistance must be positive",
                f"{p}.junction_to_case_k_w", [c.id])
        if c.temperature_limit_k is not None and not c.temperature_limit_k > 0:
            err("invalid_temperature", f"{c.name}: temperature limit must be positive (K)",
                f"{p}.temperature_limit_k", [c.id])
        if c.limit_basis == "junction" and c.junction_to_case_k_w is None and c.temperature_limit_k is not None:
            warn("junction_limit_unevaluable",
                 f"{c.name}: limit is specified for the junction but no junction-to-case resistance is given; "
                 "the junction temperature cannot be calculated, so the limit will not be evaluated.",
                 f"{p}.junction_to_case_k_w", [c.id])
        if cavity and size_ok:
            lo = (c.position_m.x, c.position_m.y, c.position_m.z)
            hi = tuple(lo[k] + (c.size_m.x, c.size_m.y, c.size_m.z)[k] for k in range(3))
            if any(lo[k] < -TOL or hi[k] > cavity[k] + TOL for k in range(3)):
                err("outside_enclosure", f"{c.name} extends outside the internal cavity", f"{p}.position_m", [c.id])

    for (i, a), (j, b) in combinations(enumerate(project.components), 2):
        vol = _overlap_volume(a, b)
        if vol > TOL**2:
            err("overlap", f"{a.name} and {b.name} overlap ({vol * 1e9:.1f} mm^3); solids cannot interpenetrate",
                f"components[{j}].position_m", [a.id, b.id])

    if not project.components:
        warn("no_components", "No components defined")
    elif sum(c.power_w for c in project.components) == 0 and not any(f.heat_to_air_w for f in project.fans):
        warn("no_heat", "Total heat generation is zero; all temperatures will equal the boundary temperatures")

    # Connections ----------------------------------------------------------------------
    comp_ids = {c.id for c in project.components}
    sink_ids = {h.id for h in project.heat_sinks}
    connected_pairs: set[frozenset[str]] = set()
    for i, cn in enumerate(project.connections):
        p = f"connections[{i}]"
        for end in ("a", "b"):
            ref = getattr(cn, end)
            if not _valid_ref(ref, comp_ids, sink_ids):
                err("invalid_reference", f"Connection '{cn.name}': end {end.upper()} references '{ref}', which does "
                    "not exist", f"{p}.{end}")
        if cn.a == cn.b:
            err("invalid_reference", f"Connection '{cn.name}' connects a node to itself", p)
        connected_pairs.add(frozenset((cn.a, cn.b)))
        m = cn.model
        if m.type == "heat_pipe":
            if not m.resistance_k_w > 0:
                err("invalid_resistance", f"Connection '{cn.name}': heat-pipe resistance must be positive",
                    f"{p}.model.resistance_k_w")
            if m.max_heat_w is not None and not m.max_heat_w > 0:
                err("invalid_power", f"Connection '{cn.name}': heat-pipe Q_max must be positive", f"{p}.model.max_heat_w")
            if m.max_heat_w is None:
                warn("heat_pipe_no_qmax", f"Connection '{cn.name}': no heat-pipe transport limit (Q_max) given; "
                     "dry-out cannot be checked.", f"{p}.model.max_heat_w")
        elif m.type == "resistance":
            if not m.resistance_k_w > 0:
                err("invalid_resistance", f"Connection '{cn.name}': resistance must be positive (zero resistance "
                    "would force equal temperatures; merge the nodes instead)", f"{p}.model.resistance_k_w")
        else:
            if not m.area_m2 > 0:
                err("invalid_geometry", f"Connection '{cn.name}': area must be positive", f"{p}.model.area_m2")
            if not m.layers and not m.contact_resistance_m2k_w > 0:
                err("invalid_connection", f"Connection '{cn.name}': at least one layer or a contact resistance is "
                    "required", f"{p}.model.layers")
            if m.contact_resistance_m2k_w < 0:
                err("invalid_resistance", f"Connection '{cn.name}': contact resistance cannot be negative",
                    f"{p}.model.contact_resistance_m2k_w")
            for k, layer in enumerate(m.layers):
                need_material(layer.material_id, f"{p}.model.layers[{k}].material_id")
                if not layer.thickness_m > 0:
                    err("invalid_geometry", f"Connection '{cn.name}': layer {k + 1} thickness must be positive",
                        f"{p}.model.layers[{k}].thickness_m")

    # Contact without a defined conduction path (informational)
    for a, b in combinations(project.components, 2):
        if _contact_area(a, b) > 0 and frozenset((f"component:{a.id}", f"component:{b.id}")) not in connected_pairs:
            info("contact_without_connection",
                 f"{a.name} touches {b.name} but no thermal connection is defined between them; contact "
                 "conduction is not modelled (the touching faces are treated as non-convecting).", None, [a.id, b.id])

    # Fans -----------------------------------------------------------------------------
    for i, fan in enumerate(project.fans):
        p = f"fans[{i}]"
        if fan.heat_to_air_w < 0:
            err("invalid_power", f"{fan.name}: fan heat cannot be negative", f"{p}.heat_to_air_w")
        if fan.airflow_mode == "curve":
            for e in af.validate_curve([(q.flow_m3_s, q.pressure_pa) for q in fan.curve]):
                err("invalid_fan_curve", f"{fan.name}: fan curve invalid: {e}", f"{p}.curve")
            if not fan.curve_density_kg_m3 > 0:
                err("invalid_fan_curve", f"{fan.name}: curve reference density must be positive", f"{p}.curve_density_kg_m3")
            if fan.enabled and not project.vents and not project.airflow.additional_resistance_pa_s2_m6 > 0:
                err("no_flow_path", f"{fan.name}: the fan operating point needs a flow path. Add vent openings or an "
                    "additional flow resistance; a sealed enclosure has no through-flow.", f"{p}.airflow_mode")
        else:
            if fan.operating_airflow_m3_s < 0:
                err("invalid_airflow", f"{fan.name}: airflow cannot be negative", f"{p}.operating_airflow_m3_s")
            if fan.rated_free_air_flow_m3_s is not None and fan.operating_airflow_m3_s > fan.rated_free_air_flow_m3_s:
                warn("airflow_exceeds_rating",
                     f"{fan.name}: operating airflow exceeds the rated free-air flow. Installed flow is normally lower "
                     "than free-air flow because of system pressure losses.", f"{p}.operating_airflow_m3_s")
    if project.airflow.additional_resistance_pa_s2_m6 < 0:
        err("invalid_resistance", "Additional flow resistance cannot be negative", "airflow.additional_resistance_pa_s2_m6")
    axes = {FAN_AXIS[f.face] for f in project.fans
            if f.enabled and (f.operating_airflow_m3_s > 0 or f.airflow_mode == "curve")}
    if len(axes) > 1:
        warn("mixed_fan_axes", "Enabled fans drive flow along different axes; the internal velocity estimate uses "
             "the axis of the largest fan and the total flow.")

    # Vents ----------------------------------------------------------------------------
    for i, v in enumerate(project.vents):
        p = f"vents[{i}]"
        if not (v.width_m > 0 and v.height_m > 0):
            err("invalid_geometry", f"{v.name}: opening width and height must be positive", p)
        if not 0 < v.free_area_ratio <= 1:
            err("invalid_vent", f"{v.name}: free-area ratio must lie in (0, 1]", f"{p}.free_area_ratio")
        if not 0 < v.discharge_coefficient <= 1:
            err("invalid_vent", f"{v.name}: discharge coefficient must lie in (0, 1]", f"{p}.discharge_coefficient")
        if cavity and v.width_m > 0 and v.height_m > 0:
            lo, hi = vent_rect(v, cavity)
            u, w = _in_plane(v.face)
            if lo[0] < -TOL or hi[0] > cavity[u] + TOL or lo[1] < -TOL or hi[1] > cavity[w] + TOL:
                err("outside_enclosure", f"{v.name} does not fit within the inner area of the {v.face} face", p)
        if enc.faces[v.face].type == "fixed_temperature":
            warn("vent_on_fixed_face", f"{v.name} is on a fixed-temperature face; the face temperature is still "
                 "imposed over the remaining area.", p)
    if project.vents and cavity:
        if not any(f.enabled and (f.operating_airflow_m3_s > 0 or f.airflow_mode == "curve") for f in project.fans):
            if project.airflow.stack_ventilation and stack_groups(project, cavity) is None:
                info("stack_single_level", "All vents are at the same height: buoyancy-driven (stack) ventilation needs "
                     "openings at different heights; two-way flow through a single level is not modelled.", "vents")

    # Heat sinks -----------------------------------------------------------------------
    for i, hs in enumerate(project.heat_sinks):
        p = f"heat_sinks[{i}]"
        need_material(hs.material_id, f"{p}.material_id")
        fa = fin_array(hs)
        arr_errs = hsm.validate_array(fa)
        for e in arr_errs:
            err("invalid_heat_sink", f"{hs.name}: {e}", p, [hs.id])
        if hs.interface.material_id is not None:
            need_material(hs.interface.material_id, f"{p}.interface.material_id")
            if not hs.interface.thickness_m > 0:
                err("invalid_heat_sink", f"{hs.name}: interface layer thickness must be positive", f"{p}.interface.thickness_m")
        if hs.interface.contact_resistance_m2k_w < 0:
            err("invalid_resistance", f"{hs.name}: contact resistance cannot be negative", f"{p}.interface")
        if hs.emissivity is not None and not 0 <= hs.emissivity <= 1:
            err("invalid_emissivity", f"{hs.name}: emissivity must lie in [0, 1]", f"{p}.emissivity")
        if hs.flow == "manual" and not (hs.approach_velocity_m_s is not None and hs.approach_velocity_m_s >= 0):
            err("invalid_velocity", f"{hs.name}: manual flow needs a non-negative approach velocity", f"{p}.approach_velocity_m_s")
        kind, _, ref = hs.mount.partition(":")
        if kind == "component":
            if not any(c.id == ref for c in project.components):
                err("invalid_reference", f"{hs.name}: mounted on unknown component '{ref}'", f"{p}.mount", [hs.id])
                continue
            if hs.fin_direction == "z":
                err("invalid_heat_sink", f"{hs.name}: a component-mounted sink has upright fins; channels must run "
                    "along x or y", f"{p}.fin_direction", [hs.id])
                continue
        elif kind == "wall" and ref in FACES:
            if hs.fin_direction == "xyz"[FACE_NORMAL[ref]]:
                err("invalid_heat_sink", f"{hs.name}: channels must run along the {ref} face, not normal to it",
                    f"{p}.fin_direction", [hs.id])
                continue
            if enc.faces[ref].type == "fixed_temperature":
                warn("sink_on_fixed_face", f"{hs.name}: mounted on a fixed-temperature face; it cannot change that "
                     "face's temperature.", f"{p}.mount", [hs.id])
        else:
            err("invalid_reference", f"{hs.name}: mount must be 'component:<id>' or 'wall:<face>'", f"{p}.mount", [hs.id])
            continue
        if cavity and not arr_errs:
            lo, hi = sink_box(hs, project, cavity)
            if kind == "component":
                if any(lo[k] < -TOL or hi[k] > cavity[k] + TOL for k in range(3)):
                    err("outside_enclosure", f"{hs.name} extends outside the internal cavity", p, [hs.id])
                if sink_contact_area(hs, project) <= 0:
                    err("invalid_heat_sink", f"{hs.name} does not touch its component", p, [hs.id])
                for c in project.components:
                    if c.id != ref and _box_overlap(lo, hi, *_box(c)) > TOL**2:
                        err("overlap", f"{hs.name} overlaps {c.name}", p, [hs.id, c.id])
            else:
                n = FACE_NORMAL[ref]
                t_w = enc.wall_thickness_m
                if any(lo[k] < -t_w - TOL or hi[k] > cavity[k] + t_w + TOL for k in range(3) if k != n):
                    err("outside_enclosure", f"{hs.name} base extends beyond the {ref} face", p, [hs.id])

    return issues


def _valid_ref(ref: str, comp_ids: set[str], sink_ids: set[str] = frozenset()) -> bool:
    if ref == "air":
        return True
    if ref.startswith("heatsink:"):
        return ref.split(":", 1)[1] in sink_ids
    if ref.startswith("component:"):
        return ref.split(":", 1)[1] in comp_ids
    if ref.startswith("wall:"):
        return ref.split(":", 1)[1] in FACES
    return False


# --------------------------------------------------------------------------------------
# Geometry helpers
# --------------------------------------------------------------------------------------

def cavity_size(project: Project) -> tuple[float, float, float]:
    s, t = project.enclosure.size_m, project.enclosure.wall_thickness_m
    return (s.x - 2 * t, s.y - 2 * t, s.z - 2 * t)


def _box(c: Component):
    lo = (c.position_m.x, c.position_m.y, c.position_m.z)
    sz = (c.size_m.x, c.size_m.y, c.size_m.z)
    return lo, tuple(lo[k] + sz[k] for k in range(3))


def _overlap_volume(a: Component, b: Component) -> float:
    (alo, ahi), (blo, bhi) = _box(a), _box(b)
    v = 1.0
    for k in range(3):
        d = min(ahi[k], bhi[k]) - max(alo[k], blo[k])
        if d <= 0:
            return 0.0
        v *= d
    return v


def _rect_overlap(alo, ahi, blo, bhi, axes) -> float:
    area = 1.0
    for k in axes:
        d = min(ahi[k], bhi[k]) - max(alo[k], blo[k])
        if d <= 0:
            return 0.0
        area *= d
    return area


def _contact_area(a: Component, b: Component) -> float:
    (alo, ahi), (blo, bhi) = _box(a), _box(b)
    total = 0.0
    for n in range(3):
        others = [k for k in range(3) if k != n]
        if abs(ahi[n] - blo[n]) < 1e-7 or abs(bhi[n] - alo[n]) < 1e-7:
            total += _rect_overlap(alo, ahi, blo, bhi, others)
    return total


def _box_overlap(alo, ahi, blo, bhi) -> float:
    v = 1.0
    for k in range(3):
        d = min(ahi[k], bhi[k]) - max(alo[k], blo[k])
        if d <= 0:
            return 0.0
        v *= d
    return v


def _in_plane(face: str) -> tuple[int, int]:
    """In-plane axes of a face: (width axis, height axis)."""
    n = FACE_NORMAL[face]
    u, w = [k for k in range(3) if k != n]
    return u, w


def vent_rect(v, cavity) -> tuple[tuple[float, float], tuple[float, float]]:
    u, w = _in_plane(v.face)
    c = (v.center_m.x, v.center_m.y, v.center_m.z) if v.center_m else tuple(x / 2 for x in cavity)
    return (c[u] - v.width_m / 2, c[w] - v.height_m / 2), (c[u] + v.width_m / 2, c[w] + v.height_m / 2)


def vent_effective_area(v) -> float:
    return v.discharge_coefficient * v.free_area_ratio * v.width_m * v.height_m


def vent_height(v, cavity) -> float:
    """Elevation of a vent centre (m, cavity frame)."""
    if v.face == "top":
        return cavity[2]
    if v.face == "bottom":
        return 0.0
    return v.center_m.z if v.center_m else cavity[2] / 2


def stack_groups(project: Project, cavity):
    """Split vents into lower (inlet) and upper (outlet) sets about the area-weighted mean height.

    Returns None when all openings are at one level."""
    vs = [(vent_effective_area(v), vent_height(v, cavity), v) for v in project.vents
          if v.width_m > 0 and v.height_m > 0 and v.free_area_ratio > 0 and v.discharge_coefficient > 0]
    if len(vs) < 2:
        return None
    zs = [z for _, z, _ in vs]
    if max(zs) - min(zs) < 1e-6:
        return None
    total = sum(a for a, _, _ in vs)
    zm = sum(a * z for a, z, _ in vs) / total
    low = [(a, z, v) for a, z, v in vs if z <= zm + 1e-12]
    high = [(a, z, v) for a, z, v in vs if z > zm + 1e-12]
    if not low or not high:
        return None
    a_in, a_out = sum(a for a, _, _ in low), sum(a for a, _, _ in high)
    z_in = sum(a * z for a, z, _ in low) / a_in
    z_out = sum(a * z for a, z, _ in high) / a_out
    return {"a_in_m2": a_in, "a_out_m2": a_out, "height_m": z_out - z_in,
            "inlets": [v.id for _, _, v in low], "outlets": [v.id for _, _, v in high]}


def fin_array(hs) -> "hsm.FinArray":
    return hsm.FinArray(hs.length_m, hs.width_m, hs.base_thickness_m, hs.fin_count, hs.fin_height_m, hs.fin_thickness_m)


def sink_box(hs, project: Project, cavity):
    """Bounding box (lo, hi) of a heat sink in cavity coordinates (wall-mounted sinks lie outside)."""
    kind, _, ref = hs.mount.partition(":")
    depth = hs.base_thickness_m + hs.fin_height_m
    if kind == "component":
        c = next(c for c in project.components if c.id == ref)
        (clo, chi) = _box(c)
        cx, cy = (clo[0] + chi[0]) / 2, (clo[1] + chi[1]) / 2
        ex, ey = (hs.length_m, hs.width_m) if hs.fin_direction == "x" else (hs.width_m, hs.length_m)
        return (cx - ex / 2, cy - ey / 2, chi[2]), (cx + ex / 2, cy + ey / 2, chi[2] + depth)
    n = FACE_NORMAL[ref]
    t = project.enclosure.wall_thickness_m
    centre = [hs.center_m.x, hs.center_m.y, hs.center_m.z] if hs.center_m else [x / 2 for x in cavity]
    lo, hi = [0.0] * 3, [0.0] * 3
    for k in range(3):
        if k == n:
            continue
        ext = hs.length_m if "xyz"[k] == hs.fin_direction else hs.width_m
        lo[k], hi[k] = centre[k] - ext / 2, centre[k] + ext / 2
    if FACE_HIGH[ref]:
        lo[n], hi[n] = cavity[n] + t, cavity[n] + t + depth
    else:
        lo[n], hi[n] = -t - depth, -t
    return tuple(lo), tuple(hi)


def sink_contact_area(hs, project: Project) -> float:
    kind, _, ref = hs.mount.partition(":")
    if kind != "component":
        return hs.length_m * hs.width_m
    c = next((c for c in project.components if c.id == ref), None)
    if c is None:
        return 0.0
    lo, hi = sink_box(hs, project, cavity_size(project))
    clo, chi = _box(c)
    return _rect_overlap(lo, hi, clo, chi, (0, 1))


def component_faces(c: Component, all_components: list[Component], cavity) -> list[dict]:
    """Return the six faces of a component box with their area exposed to internal air.

    A face is covered where it lies flush against a cavity wall or against another component.
    Cut-outs (through z) remove area from the top and bottom faces and length from the sides they open;
    their walls form an extra vertical face "cutouts" (hole and notch walls exposed to air).
    """
    walls = outline.wall_lengths(c) if c.cutouts else None
    solid = outline.solid_area(c) if c.cutouts else None
    lo, hi = _box(c)
    size = (c.size_m.x, c.size_m.y, c.size_m.z)
    faces = []
    names = {(0, -1): "left", (0, 1): "right", (1, -1): "front", (1, 1): "back", (2, -1): "bottom", (2, 1): "top"}
    for (n, sign), name in names.items():
        others = [k for k in range(3) if k != n]
        area = size[others[0]] * size[others[1]]
        plane = lo[n] if sign < 0 else hi[n]
        wall_plane = 0.0 if sign < 0 else cavity[n]
        covered = area if abs(plane - wall_plane) < 1e-7 else 0.0
        if covered < area:
            for o in all_components:
                if o.id == c.id:
                    continue
                olo, ohi = _box(o)
                oplane = ohi[n] if sign < 0 else olo[n]
                if abs(oplane - plane) < 1e-7:
                    covered += _rect_overlap(lo, hi, olo, ohi, others)
        if walls is not None:  # cut-outs: scale the box face to the solid part
            full = area
            area = solid if n == 2 else walls[name] * size[2]
            covered *= area / full
        exposed = area - covered
        if exposed < 1e-9 * max(area, 1e-30):  # round-off from coincident rectangles
            exposed = 0.0
        if n == 2:
            orientation = "horizontal_up" if sign > 0 else "horizontal_down"
            length = area / (2 * (size[others[0]] + size[others[1]]))
        else:
            orientation = "vertical"
            length = size[2]
        faces.append({"face": name, "normal_axis": n, "area_m2": area, "exposed_area_m2": exposed,
                      "orientation": orientation, "natural_length_m": length})
    if walls is not None and walls["cutouts"] > 0:
        a = walls["cutouts"] * size[2]
        faces.append({"face": "cutouts", "normal_axis": None, "area_m2": a, "exposed_area_m2": a,
                      "orientation": "vertical", "natural_length_m": size[2]})
    return faces


# --------------------------------------------------------------------------------------
# Network construction
# --------------------------------------------------------------------------------------

STANDARD_ASSUMPTIONS = [
    "Lumped-parameter model: each component body, the internal air and each wall surface is represented by a "
    "single uniform temperature. No spatial temperature field is computed.",
    "Internal air is treated as well mixed at a single temperature; with ventilation, exhaust air leaves at that "
    "temperature and inlet air enters at ambient temperature.",
    "Convection coefficients come from isolated flat-plate correlations (Incropera 7th ed.). Applying them to "
    "enclosure interiors and small component faces is an engineering approximation; out-of-range evaluations "
    "are flagged.",
    "Internal radiation between components and walls is neglected. Omitting this heat path tends to over-predict "
    "component temperatures.",
    "Touching parts exchange heat by conduction only through explicitly defined thermal connections.",
    "Wall conduction: through-thickness L/(kA) per face, plus lateral conduction between adjacent faces along a "
    "1-D path from each face centroid to the shared edge.",
    "Component temperatures are lumped body/case estimates. Junction temperatures are reported only where a "
    "junction-to-case resistance is supplied.",
]


def build(project: Project, transient=None) -> BuiltModel:
    """Validate and build the network. Raises ModelError listing all validation errors."""
    issues = validate(project)
    errors = [i for i in issues if i.severity == "error"]
    if errors:
        raise ValidationFailed(issues)

    mats = resolve_materials(project)
    env = project.environment
    enc = project.enclosure
    p_atm = env.pressure_pa
    T_amb = env.ambient_temperature_k
    T_sur = env.surroundings_temperature_k if env.surroundings_temperature_k is not None else T_amb
    net = ThermalNetwork()
    assumptions = list(STANDARD_ASSUMPTIONS)
    model = BuiltModel(net, [i for i in issues if i.severity != "error"], assumptions, mats)

    if env.surroundings_temperature_k is None and env.radiation_enabled:
        assumptions.append(f"Radiation surroundings temperature assumed equal to ambient ({T_amb:.2f} K).")

    # --- fans / airflow (possibly time-dependent) --------------------------------------
    fans = project.fans
    fan_sched = (transient.fan_schedules if transient else {}) or {}

    def fan_on(fan, t):
        steps = fan_sched.get(fan.id)
        if t is None or not steps:
            return fan.enabled
        state = fan.enabled
        for st in sorted(steps, key=lambda s: s.time_s):
            if t >= st.time_s - 1e-12:
                state = st.enabled
        return state

    cav = cavity_size(project)
    rho_in = air.density(T_amb, p_atm)
    vent_area = sum(vent_effective_area(v) for v in project.vents)
    c_sys = af.system_coefficient(rho_in, vent_area, project.airflow.additional_resistance_pa_s2_m6)
    op_cache: dict[frozenset, af.OperatingPoint] = {}

    def operating(t) -> af.OperatingPoint:
        on = frozenset(f.id for f in fans if fan_on(f, t))
        if on not in op_cache:
            curves = {f.id: af.FanCurve.from_points([(q.flow_m3_s, q.pressure_pa) for q in f.curve],
                                                    rho_in / f.curve_density_kg_m3)
                      for f in fans if f.id in on and f.airflow_mode == "curve"}
            fixed = {f.id: f.operating_airflow_m3_s for f in fans if f.id in on and f.airflow_mode == "manual"}
            op_cache[on] = af.operating_point(curves, fixed, c_sys)
        return op_cache[on]

    def airflow(t):
        op = operating(t)
        flows = {fid: q for fid, q in op.fan_flows_m3_s.items() if q > 0}
        if not flows:
            return 0.0, None
        axis = FAN_AXIS[next(f.face for f in fans if f.id == max(flows, key=flows.get))]
        return op.total_flow_m3_s, axis

    fans_time_dependent = bool(transient) and any(fan_sched.get(f.id) for f in fans)
    has_fan_flow = any(f.airflow_mode == "curve" or f.operating_airflow_m3_s > 0 for f in fans)

    # Internal solids (components + internally mounted heat sinks) reduce the free flow area.
    internal_sinks = [h for h in project.heat_sinks if h.mount.startswith("component:")]
    solid_volume = sum(outline.solid_area(c) * c.size_m.z for c in project.components) + sum(
        fin_array(h).solid_volume_m3 for h in internal_sinks)
    cav_volume_ = cav[0] * cav[1] * cav[2]

    def internal_velocity(t):
        flow, axis = airflow(t)
        if axis is None:
            return 0.0, None
        free_area = (cav_volume_ - solid_volume) / cav[axis]  # volume-averaged free cross-section
        return flow / free_area, axis

    if has_fan_flow:
        curve_fans = [f for f in fans if f.airflow_mode == "curve"]
        assumptions.append(
            ("Fan airflow: " + ("operating point from the fan curve(s) and the flow-path resistance "
             "(vent orifices dp = rho/2 (Q/(Cd phi A))^2 plus the additional K Q^2); fan pressure scaled by "
             "rho_inlet / rho_curve; curve fans in parallel; reverse flow and fan-to-fan interaction are not modelled. "
             if curve_fans else "")
            + ("Manual-mode fan flow is the user-supplied installed operating-point estimate. "
               if any(f.airflow_mode == "manual" and f.operating_airflow_m3_s > 0 for f in fans) else "")
            + "Internal forced-convection velocity = total airflow / volume-averaged free cross-section normal to "
            "the flow axis (cavity volume minus solids, divided by the cavity length along the axis), mixed with "
            "natural convection (n = 3). Surfaces normal to the flow axis use natural convection only.")
        )

    # --- boundaries --------------------------------------------------------------------
    net.add_node(Node("ambient", "Ambient air", "boundary", fixed_temperature_k=T_amb))
    if env.radiation_enabled:
        net.add_node(Node("surroundings", "Radiation surroundings", "boundary", fixed_temperature_k=T_sur))

    # --- internal air ------------------------------------------------------------------
    cav_volume = cav_volume_
    air_volume = cav_volume - solid_volume
    if air_volume <= 0:
        raise ValidationFailed([Issue("error", "no_air_volume", "Components fill the entire cavity; no air volume")])
    fan_heat = sum(f.heat_to_air_w for f in fans if f.enabled)
    air_node = net.add_node(Node(
        "air", "Internal air", "air",
        heat_w=fan_heat,
        capacitance_j_k=air.density(T_amb, p_atm) * air.CP_AIR * air_volume,
        meta={"volume_m3": air_volume},
    ))
    if fan_heat:
        assumptions.append(f"Fan motor dissipation of {fan_heat:g} W is added to the internal air.")
    if transient and fans_time_dependent:
        air_node.heat_schedule = lambda t: sum(f.heat_to_air_w for f in fans if fan_on(f, t))

    # --- enclosure walls ---------------------------------------------------------------
    wm = mats[enc.material_id]
    t = enc.wall_thickness_m
    ext = (enc.size_m.x, enc.size_m.y, enc.size_m.z)
    mid = tuple(e - t for e in ext)
    eps = enc.outer_emissivity if enc.outer_emissivity is not None else wm.emissivity
    if env.radiation_enabled and eps is None:
        model.issues.append(Issue("warning", "no_emissivity",
                                  f"Wall material '{wm.name}' has no emissivity and none is set on the enclosure; "
                                  "external radiation is excluded.", "enclosure.outer_emissivity"))
    radiation_on = env.radiation_enabled and eps is not None and eps > 0
    shell_volume = ext[0] * ext[1] * ext[2] - cav_volume
    mid_areas = {f: _face_dims(f, mid)[0] * _face_dims(f, mid)[1] for f in FACES}
    cap_scale = shell_volume / (t * sum(mid_areas.values()))  # distributes the exact shell volume
    geometry = {"cavity_m": cav, "external_m": ext, "air_volume_m3": air_volume, "shell_volume_m3": shell_volume,
                "faces": {}}
    vent_by_face = {f: sum(v.width_m * v.height_m for v in project.vents if v.face == f) for f in FACES}
    sink_by_face = {f: sum(h.length_m * h.width_m for h in project.heat_sinks if h.mount == f"wall:{f}") for f in FACES}

    for f in FACES:
        fb = enc.faces[f]
        a_in = _area(_face_dims(f, cav)) - vent_by_face[f]
        a_out = _area(_face_dims(f, ext)) - vent_by_face[f] - sink_by_face[f]
        a_mid = mid_areas[f]
        cap = wm.density_kg_m3 * wm.specific_heat_j_kgk * t * a_mid * cap_scale
        geometry["faces"][f] = {"inner_area_m2": a_in, "outer_area_m2": a_out, "mid_area_m2": a_mid,
                                "boundary": fb.type, "vent_area_m2": vent_by_face[f],
                                "heat_sink_footprint_m2": sink_by_face[f]}
        net.add_node(Node(f"wall:{f}:in", f"Wall {f} (inner)", "wall_inner", capacitance_j_k=cap / 2,
                          meta={"face": f}))
        fixed = fb.temperature_k if fb.type == "fixed_temperature" else None
        net.add_node(Node(f"wall:{f}:out", f"Wall {f} (outer)", "wall_outer", fixed_temperature_k=fixed,
                          capacitance_j_k=cap / 2, meta={"face": f}))

        # Through-thickness conduction
        net.add_conductor(_conduction_conductor(
            f"cond:wall:{f}", f"wall:{f}:in", f"wall:{f}:out", f"Wall {f}: conduction through thickness",
            wm, t, a_mid, {"face": f}))

        # Internal convection air -> wall inner surface
        if a_in > 0:
            net.add_conductor(_internal_wall_convection(f, a_in, cav, env, p_atm, internal_velocity, fans_time_dependent))

        # External boundary
        if fb.type == "ambient" and a_out > 0:
            net.add_conductor(_external_convection(f, a_out, ext, env, p_atm))
            if radiation_on:
                net.add_conductor(_radiation_conductor(f, a_out, eps))

    # Lateral conduction between adjacent faces (each half-thickness layer)
    for f1, f2 in combinations(FACES, 2):
        n1, n2 = FACE_NORMAL[f1], FACE_NORMAL[f2]
        if n1 == n2:
            continue
        e = 3 - n1 - n2
        edge_len = mid[e]
        path1, path2 = mid[n2] / 2, mid[n1] / 2
        for layer in ("in", "out"):
            net.add_conductor(_lateral_conductor(f1, f2, layer, wm, t / 2, edge_len, path1, path2))

    # --- components --------------------------------------------------------------------
    power_sched = (transient.power_schedules if transient else {}) or {}
    for c in project.components:
        m = mats[c.material_id]
        vol = outline.solid_area(c) * c.size_m.z  # cut-outs remove material
        has_j = c.junction_to_case_k_w is not None
        sched = power_sched.get(c.id)
        sched_fn = _step_fn(c.power_w, [(s.time_s, s.power_w) for s in sched]) if (transient and sched) else None
        faces = component_faces(c, project.components, cav)
        for hs in project.heat_sinks:  # the sink base covers part of the top face
            if hs.mount == f"component:{c.id}":
                top = next(fc for fc in faces if fc["face"] == "top")
                top["exposed_area_m2"] = max(0.0, top["exposed_area_m2"] - sink_contact_area(hs, project))
        exposed = sum(fc["exposed_area_m2"] for fc in faces)
        net.add_node(Node(
            f"component:{c.id}", c.name, "component",
            heat_w=0.0 if has_j else c.power_w,
            heat_schedule=None if has_j else sched_fn,
            capacitance_j_k=m.density_kg_m3 * m.specific_heat_j_kgk * vol,
            meta={"component_id": c.id, "exposed_area_m2": exposed, "volume_m3": vol,
                  "faces": [{k: v for k, v in fc.items()} for fc in faces]},
        ))
        if has_j:
            net.add_node(Node(f"junction:{c.id}", f"{c.name} (junction)", "junction", heat_w=c.power_w,
                              heat_schedule=sched_fn, capacitance_j_k=0.0, meta={"component_id": c.id}))
            g = 1.0 / c.junction_to_case_k_w
            net.add_conductor(Conductor.constant(
                f"rjc:{c.id}", f"junction:{c.id}", f"component:{c.id}", "junction",
                f"{c.name}: junction to case", g,
                {"model": "Junction-to-case resistance (user supplied)", "formula": "G = 1 / R_jc",
                 "inputs": {"R_jc_k_w": c.junction_to_case_k_w}}, component_id=c.id))
        if exposed > 0:
            net.add_conductor(_component_convection(c, faces, env, p_atm, internal_velocity, fans_time_dependent))

    # --- heat sinks --------------------------------------------------------------------
    for hs in project.heat_sinks:
        _add_heat_sink(net, model, hs, project, mats, env, p_atm, internal_velocity, fans_time_dependent, radiation_on)

    # --- ventilation -------------------------------------------------------------------
    stack = stack_groups(project, cav) if (project.vents and project.airflow.stack_ventilation) else None
    if stack:
        def stack_eval(Ta, Tb, tt):  # a = air, b = ambient
            if airflow(tt)[0] > 0:
                return 0.0, {"model": "Stack ventilation (inactive: fans moving air)", "conductance_w_k": 0.0,
                             "inputs": {"fan_flow_m3_s": airflow(tt)[0]}}
            dT = max(abs(Ta - Tb), corr.MIN_DELTA_T)
            t_in = max(Ta, Tb)
            q = af.stack_flow(stack["a_in_m2"], stack["a_out_m2"], stack["height_m"], t_in, t_in - dT)
            G = rho_in * air.CP_AIR * q
            return G, {"model": "Stack (buoyancy-driven) ventilation through vent openings",
                       "formula": "Q = A* sqrt(2 g H dT / T_in),  1/A*^2 = 1/A_in^2 + 1/A_out^2,  G = rho cp Q",
                       "reference": "Orifice equation with stack pressure; ASHRAE Handbook—Fundamentals, "
                                    "Ventilation and Infiltration (stack effect)",
                       "inputs": {"a_in_effective_m2": stack["a_in_m2"], "a_out_effective_m2": stack["a_out_m2"],
                                  "height_m": stack["height_m"], "delta_t_k": dT, "rho_kg_m3": rho_in},
                       "airflow_m3_s": q, "conductance_w_k": G, "within_validity_range": True}
        net.add_conductor(Conductor("stack", "air", "ambient", "advection", "Natural ventilation (stack effect)",
                                    stack_eval, nonlinear=True, time_dependent=fans_time_dependent))
        assumptions.append(
            "Stack ventilation: lower vents act as inlets and upper vents as outlets (split at the area-weighted "
            "mean height); flow follows the orifice equation driven by the buoyancy pressure of the well-mixed "
            "internal air. It is switched off while fans move air (forced flow assumed to dominate). Wind effects "
            "are not modelled.")
    model.geometry_airflow = {"vent_effective_area_m2": vent_area, "system_coefficient": c_sys, "stack": stack,
                              "rho_inlet_kg_m3": rho_in}
    model.operating = operating

    if has_fan_flow:
        def vent_eval(Ta, Tb, tt):
            flow, _ = airflow(tt)
            G = rho_in * air.CP_AIR * flow
            op = operating(tt)
            return G, {"model": "Ventilation air exchange (well-mixed)",
                       "formula": "Q = rho cp V_dot (T_air - T_inlet),  G = rho cp V_dot",
                       "inputs": {"rho_kg_m3": rho_in, "cp_j_kgk": air.CP_AIR, "airflow_m3_s": flow,
                                  "inlet_temperature_k": T_amb, "operating_pressure_pa": op.pressure_pa,
                                  "fan_flows_m3_s": op.fan_flows_m3_s},
                       "reference": "Energy balance on the enclosure air volume", "conductance_w_k": G}
        net.add_conductor(Conductor("vent", "air", "ambient", "advection", "Ventilation (fans)", vent_eval,
                                    time_dependent=fans_time_dependent))

    # --- user connections --------------------------------------------------------------
    for cn in project.connections:
        a, b = _ref_to_node(cn.a, project), _ref_to_node(cn.b, project)
        net.add_conductor(_user_connection(cn, a, b, mats))

    model.geometry = geometry
    return model


class ValidationFailed(ModelError):
    def __init__(self, issues: list[Issue]):
        errors = [i for i in issues if i.severity == "error"]
        super().__init__("validation_failed", f"{len(errors)} validation error(s): " + "; ".join(e.message for e in errors))
        self.issues = issues


def _ref_to_node(ref: str, project: Project) -> str:
    if ref == "air" or ref.startswith("heatsink:"):
        return ref
    if ref.startswith("wall:"):
        return f"{ref}:in"
    return ref  # component:<id>


def _face_dims(face: str, dims) -> tuple[float, float]:
    n = FACE_NORMAL[face]
    others = [k for k in range(3) if k != n]
    return dims[others[0]], dims[others[1]]


def _area(d) -> float:
    return d[0] * d[1]


def _step_fn(base: float, steps: list[tuple[float, float]]):
    steps = sorted(steps)

    def fn(t: float) -> float:
        val = base
        for ts, v in steps:
            if t >= ts - 1e-12:
                val = v
        return val
    return fn


def _conduction_conductor(cid, a, b, label, m: Material, length, area, meta) -> Conductor:
    tdep = is_temperature_dependent(m)

    def ev(Ta, Tb, t):
        Tm = 0.5 * (Ta + Tb)
        k, ok = conductivity_at(m, Tm)
        G = k * area / length
        return G, {"model": "1-D conduction", "formula": "G = k A / L", "reference": "Fourier's law",
                   "inputs": {"material": m.name, "k_w_mk": k, "k_evaluated_at_k": Tm if tdep else None,
                              "area_m2": area, "length_m": length},
                   "within_validity_range": ok,
                   "notes": [] if ok else [f"{m.name}: k(T) table extrapolated at {Tm:.1f} K"],
                   "conductance_w_k": G}
    return Conductor(cid, a, b, "conduction", label, ev, nonlinear=tdep, meta=meta)


def _lateral_conductor(f1, f2, layer, m, half_t, edge_len, path1, path2) -> Conductor:
    tdep = is_temperature_dependent(m)

    def ev(Ta, Tb, t):
        Tm = 0.5 * (Ta + Tb)
        k, ok = conductivity_at(m, Tm)
        R = (path1 + path2) / (k * half_t * edge_len)
        return 1.0 / R, {"model": "Lateral wall conduction (centroid to shared edge)",
                         "formula": "R = (d1 + d2) / (k (t/2) l_edge)", "reference": "Fourier's law (1-D estimate)",
                         "inputs": {"material": m.name, "k_w_mk": k, "half_thickness_m": half_t,
                                    "edge_length_m": edge_len, "d1_m": path1, "d2_m": path2},
                         "within_validity_range": ok, "conductance_w_k": 1.0 / R}
    return Conductor(f"lat:{f1}-{f2}:{layer}", f"wall:{f1}:{layer}", f"wall:{f2}:{layer}", "conduction",
                     f"Wall lateral {f1}-{f2} ({'inner' if layer == 'in' else 'outer'} half)", ev,
                     nonlinear=tdep, meta={"faces": [f1, f2]})


def _internal_wall_convection(f, area, cav, env, p, velocity_fn, time_dep) -> Conductor:
    cs = env.internal_convection
    n = FACE_NORMAL[f]
    if n == 2:
        # Inner surface of the top wall faces down into the cavity; bottom faces up.
        orientation = "horizontal_down" if f == "top" else "horizontal_up"
        d = _face_dims(f, cav)
        L_nat = (d[0] * d[1]) / (2 * (d[0] + d[1]))
    else:
        orientation = "vertical"
        L_nat = cav[2]

    def ev(Ta, Tb, t):  # a = air, b = wall inner surface
        if cs.mode == "manual":
            h = cs.h_manual_w_m2k
            return h * area, _manual_calc(h, area)
        est = corr.natural(orientation, Tb, Ta, L_nat, p)
        u, axis = velocity_fn(t)
        if u > 0 and axis is not None and axis != n:
            est = corr.mixed(est, corr.forced_flat_plate(Tb, Ta, u, cav[axis], p))
        return est.h * area, _conv_calc(est, area, {"surface": f"inner {f} wall", "velocity_m_s": u})

    return Conductor(f"conv:in:{f}", "air", f"wall:{f}:in", "convection", f"Internal air to wall {f}", ev,
                     nonlinear=cs.mode != "manual", time_dependent=time_dep, meta={"face": f, "side": "internal"})


def _external_convection(f, area, ext, env, p) -> Conductor:
    cs = env.external_convection
    n = FACE_NORMAL[f]
    if n == 2:
        orientation = "horizontal_up" if f == "top" else "horizontal_down"
        d = _face_dims(f, ext)
        L_nat = (d[0] * d[1]) / (2 * (d[0] + d[1]))
    else:
        orientation = "vertical"
        L_nat = ext[2]
    u = env.external_air_velocity_m_s

    def ev(Ta, Tb, t):  # a = wall outer surface, b = ambient
        if cs.mode == "manual":
            h = cs.h_manual_w_m2k
            return h * area, _manual_calc(h, area)
        est = corr.natural(orientation, Ta, Tb, L_nat, p)
        if u > 0 and n != 0:  # external flow assumed along x
            est = corr.mixed(est, corr.forced_flat_plate(Ta, Tb, u, ext[0], p))
        return est.h * area, _conv_calc(est, area, {"surface": f"outer {f} wall", "velocity_m_s": u if n != 0 else 0})

    return Conductor(f"conv:out:{f}", f"wall:{f}:out", "ambient", "convection", f"Wall {f} to ambient (convection)",
                     ev, nonlinear=cs.mode != "manual", meta={"face": f, "side": "external"})


def _radiation_conductor(f, area, eps) -> Conductor:
    def ev(Ta, Tb, t):
        G = radiation_conductance(eps, area, Ta, Tb)
        return G, {"model": "Radiation, grey surface to large surroundings",
                   "formula": "Q = eps sigma A (Ts^4 - Tsur^4),  G = eps sigma A (Ts^2 + Tsur^2)(Ts + Tsur)",
                   "reference": "Stefan-Boltzmann law; Incropera 7th ed., Eq. 1.7",
                   "inputs": {"emissivity": eps, "area_m2": area, "T_surface_k": Ta, "T_surroundings_k": Tb},
                   "h_rad_w_m2k": G / area, "conductance_w_k": G}
    return Conductor(f"rad:{f}", f"wall:{f}:out", "surroundings", "radiation", f"Wall {f} to surroundings (radiation)",
                     ev, nonlinear=True, meta={"face": f})


def _component_convection(c: Component, faces, env, p, velocity_fn, time_dep) -> Conductor:
    cs = env.internal_convection
    size = (c.size_m.x, c.size_m.y, c.size_m.z)
    exposed = [fc for fc in faces if fc["exposed_area_m2"] > 0]

    def ev(Ta, Tb, t):  # a = component, b = air
        if cs.mode == "manual":
            h = cs.h_manual_w_m2k
            A = sum(fc["exposed_area_m2"] for fc in exposed)
            return h * A, _manual_calc(h, A)
        u, axis = velocity_fn(t)
        G = 0.0
        parts = []
        valid = True
        notes: list[str] = []
        for fc in exposed:
            est = corr.natural(fc["orientation"], Ta, Tb, fc["natural_length_m"], p)
            if u > 0 and axis is not None and axis != fc["normal_axis"]:
                est = corr.mixed(est, corr.forced_flat_plate(Ta, Tb, u, size[axis], p))
            G += est.h * fc["exposed_area_m2"]
            valid = valid and est.valid
            notes += [f"{fc['face']}: {n}" for n in est.notes]
            parts.append({"face": fc["face"], "exposed_area_m2": fc["exposed_area_m2"], **est.as_dict()})
        A = sum(fc["exposed_area_m2"] for fc in exposed)
        return G, {"model": "Convection from exposed component faces", "formula": "G = sum(h_f A_f)",
                   "reference": "Incropera 7th ed., Ch. 7 and 9", "inputs": {"exposed_area_m2": A, "velocity_m_s": u},
                   "h_w_m2k": G / A, "faces": parts, "within_validity_range": valid, "notes": notes,
                   "conductance_w_k": G}

    return Conductor(f"conv:comp:{c.id}", f"component:{c.id}", "air", "convection", f"{c.name} to internal air", ev,
                     nonlinear=cs.mode != "manual", time_dependent=time_dep, meta={"component_id": c.id})


def _user_connection(cn, a, b, mats) -> Conductor:
    m = cn.model
    if m.type == "heat_pipe":
        return Conductor.constant(
            f"conn:{cn.id}", a, b, "resistance", cn.name, 1.0 / m.resistance_k_w,
            {"model": "Heat pipe (vendor effective resistance)", "formula": "G = 1 / R_hp",
             "reference": "Manufacturer data at the stated orientation; transport limit checked after solving",
             "inputs": {"R_k_w": m.resistance_k_w, "Q_max_w": m.max_heat_w, "note": m.note}},
            connection_id=cn.id, heat_pipe=True, max_heat_w=m.max_heat_w)
    if m.type == "resistance":
        return Conductor.constant(
            f"conn:{cn.id}", a, b, "resistance", cn.name, 1.0 / m.resistance_k_w,
            {"model": "Thermal resistance (user supplied)", "formula": "G = 1 / R",
             "inputs": {"R_k_w": m.resistance_k_w, "note": m.note}}, connection_id=cn.id)
    layers = [(mats[l.material_id], l.thickness_m) for l in m.layers]
    tdep = any(is_temperature_dependent(mm) for mm, _ in layers)

    def ev(Ta, Tb, t):
        Tm = 0.5 * (Ta + Tb)
        rows = []
        R = m.contact_resistance_m2k_w / m.area_m2
        ok = True
        for mm, th in layers:
            k, inr = conductivity_at(mm, Tm)
            ok = ok and inr
            r = th / (k * m.area_m2)
            R += r
            rows.append({"material": mm.name, "thickness_m": th, "k_w_mk": k, "R_k_w": r})
        return 1.0 / R, {"model": "Series conduction layers" + (" + contact resistance" if m.contact_resistance_m2k_w else ""),
                         "formula": "R = sum(t_i / (k_i A)) + R''_c / A",
                         "reference": "Fourier's law; series resistance",
                         "inputs": {"area_m2": m.area_m2, "contact_resistance_m2k_w": m.contact_resistance_m2k_w,
                                    "layers": rows},
                         "within_validity_range": ok, "conductance_w_k": 1.0 / R}
    return Conductor(f"conn:{cn.id}", a, b, "conduction", cn.name, ev, nonlinear=tdep, meta={"connection_id": cn.id})


def _manual_calc(h, area):
    return {"model": "Convection, user-specified h", "formula": "G = h A", "reference": "User input",
            "inputs": {"h_w_m2k": h, "area_m2": area}, "h_w_m2k": h, "conductance_w_k": h * area,
            "within_validity_range": True}


def _conv_calc(est: corr.ConvectionEstimate, area, extra):
    return {"model": est.correlation, "formula": "G = h A,  h = Nu k / L", "reference": est.reference,
            "inputs": {"area_m2": area, **extra, "characteristic_length_m": est.length_m,
                       "film_temperature_k": est.film_temperature_k, "rayleigh": est.ra, "reynolds": est.re,
                       "nusselt": est.nu},
            "h_w_m2k": est.h, "within_validity_range": est.valid, "notes": est.notes, "conductance_w_k": est.h * area}


HEAT_SINK_ASSUMPTION = (
    "Heat sinks: each plate-fin sink is one node at its base temperature. A single h from the fin-channel "
    "correlations (natural: Bar-Cohen & Rohsenow; forced: Teertstra et al.; combined n = 3) is applied to fins and "
    "exposed base; fin efficiency tanh(m Lc)/(m Lc) with Lc = H + t/2; overall surface efficiency eta_o. "
    "Component-mounted sinks include base spreading resistance (Lee et al. 1995) from the contact footprint. "
    "Unducted sinks take the channel velocity equal to the approach velocity (flow bypass is not modelled, which "
    "can over-predict forced convection); ducted sinks accelerate the approach flow by the open-area ratio. "
    "Sink pressure drop is not included in the fan flow path. Internal sinks do not radiate (internal radiation "
    "is neglected); wall-mounted sinks radiate from their envelope area."
)

_SINK_CONFIG_NOTE = {
    "upright": "Horizontal base with upright fins: the vertical-channel correlation is applied with the fin height as "
               "plate height. Air enters through the open channel ends, so the actual h is typically lower.",
    "downward": "Downward-facing fins: no supported natural-convection correlation; vertical-channel correlation "
                "applied as an upper estimate.",
    "horizontal_fins": "Fins are horizontal plates (channels run horizontally on a vertical face): no supported "
                       "natural-convection correlation; vertical-channel correlation applied as an upper estimate.",
}


def _add_heat_sink(net, model, hs, project, mats, env, p, velocity_fn, time_dep, radiation_on):
    fa = fin_array(hs)
    m = mats[hs.material_id]
    kind, _, ref = hs.mount.partition(":")
    internal = kind == "component"
    nid = f"heatsink:{hs.id}"
    net.add_node(Node(nid, hs.name, "heatsink",
                      capacitance_j_k=m.density_kg_m3 * m.specific_heat_j_kgk * fa.solid_volume_m3,
                      meta={"heat_sink_id": hs.id}))
    if HEAT_SINK_ASSUMPTION not in model.assumptions:
        model.assumptions.append(HEAT_SINK_ASSUMPTION)
    fluid = "air" if internal else "ambient"
    if internal or ref == "top":
        config = "upright"
    elif ref == "bottom":
        config = "downward"
    elif hs.fin_direction == "z":
        config = "vertical_channels"
    else:
        config = "horizontal_fins"
    L_nat = fa.length_m if config in ("vertical_channels", "horizontal_fins") else fa.fin_height_m
    cs = env.internal_convection if internal else env.external_convection
    state = {"h_eff": 5.0}  # fin-side effective h referred to the base footprint (for spreading)

    def velocity(t):
        if hs.flow == "manual":
            return hs.approach_velocity_m_s or 0.0, None
        if internal:
            u, axis = velocity_fn(t)
            if u > 0 and axis is not None and "xyz"[axis] != hs.fin_direction:
                return 0.0, ("Internal flow axis is not aligned with the fin channels; forced convection through "
                             "the fins is not credited.")
            return u, None
        u = env.external_air_velocity_m_s
        if u > 0 and hs.fin_direction != "x":
            return 0.0, ("External air flow (taken along x) is not aligned with the fin channels; forced "
                         "convection is not credited.")
        return u, None

    def conv_eval(Ta, Tb, t):  # a = sink base, b = fluid
        k_f, k_ok = conductivity_at(m, Ta)
        notes: list[str] = []
        u = v_ch = None
        if cs.mode == "manual":
            h, valid, regime = cs.h_manual_w_m2k, True, "manual h"
            est_d = {"correlation": "User-specified h", "h_w_m2k": h}
        else:
            nat = corr.natural_fin_channel(Ta, Tb, fa.spacing_m, L_nat, p)
            if config != "vertical_channels":
                nat.valid = False
                nat.notes.append(_SINK_CONFIG_NOTE[config])
            u, why = velocity(t)
            if why:
                notes.append(why)
            est, regime = nat, "natural"
            if u > 0:
                v_ch = u / fa.open_fraction if hs.ducted else u
                est = corr.mixed(nat, corr.forced_fin_channel(Ta, Tb, v_ch, fa.spacing_m, fa.length_m, p))
                regime = "mixed (forced + natural, n = 3)"
            h, valid = est.h, est.valid
            notes += est.notes
            est_d = est.as_dict()
        eta_f, _m = hsm.fin_efficiency(h, k_f, fa.fin_thickness_m, fa.corrected_height_m)
        eta_o = hsm.overall_efficiency(fa, eta_f)
        G = eta_o * h * fa.total_area_m2
        state["h_eff"] = G / fa.footprint_m2
        s_opt = corr.optimum_plate_spacing(Ta, Tb, L_nat, p) if cs.mode != "manual" else None
        return G, {
            "model": "Plate-fin heat sink convection",
            "formula": "G = eta_o h A_t;  eta_f = tanh(m Lc)/(m Lc), m = sqrt(2h/(k t)), Lc = H + t/2;  "
                       "eta_o = 1 - N A_f/A_t (1 - eta_f)",
            "reference": "Incropera 7th ed., Eqs. 3.89, 3.103, 9.45; Teertstra et al. (2000)",
            "inputs": {"material": m.name, "k_w_mk": k_f, "fin_count": fa.fin_count, "fin_spacing_m": fa.spacing_m,
                       "fin_height_m": fa.fin_height_m, "fin_thickness_m": fa.fin_thickness_m,
                       "length_m": fa.length_m, "total_area_m2": fa.total_area_m2, "configuration": config,
                       "plate_height_m": L_nat, "approach_velocity_m_s": u, "channel_velocity_m_s": v_ch,
                       "ducted": hs.ducted},
            "h_w_m2k": h, "fin_efficiency": eta_f, "overall_efficiency": eta_o, "regime": regime,
            "optimum_spacing_m": s_opt, "convection": est_d, "within_validity_range": valid and k_ok,
            "notes": notes, "conductance_w_k": G,
        }

    net.add_conductor(Conductor(f"hs:conv:{hs.id}", nid, fluid, "convection",
                                f"{hs.name} to {'internal air' if internal else 'ambient'}", conv_eval,
                                nonlinear=True, time_dependent=time_dep and internal, meta={"heat_sink_id": hs.id}))

    src = f"component:{ref}" if internal else f"wall:{ref}:out"
    a_c = sink_contact_area(hs, project)
    tim = mats[hs.interface.material_id] if hs.interface.material_id else None

    def mount_eval(Ta, Tb, t):  # a = component / wall, b = sink base
        Tm = 0.5 * (Ta + Tb)
        r_c = hs.interface.contact_resistance_m2k_w / a_c
        r_tim, k_tim = 0.0, None
        if tim is not None:
            k_tim, _ = conductivity_at(tim, Tm)
            r_tim = hs.interface.thickness_m / (k_tim * a_c)
        k_b, ok = conductivity_at(m, Tb)
        sp = hsm.spreading_resistance(a_c, fa.footprint_m2, fa.base_thickness_m, k_b, state["h_eff"])
        R = r_c + r_tim + sp.total_k_w
        return 1.0 / R, {
            "model": "Heat-sink mounting: interface + base conduction + spreading",
            "formula": "R = R''c/A_c + t_TIM/(k_TIM A_c) + t_b/(k A_b) + R_sp;  R_sp = psi_avg/(sqrt(pi) k a), "
                       "psi_avg = (1/2)(1 - eps)^(3/2) Phi_c",
            "reference": "Fourier's law; Lee, Song, Au & Moran (1995) spreading resistance",
            "inputs": {"contact_area_m2": a_c, "base_area_m2": fa.footprint_m2,
                       "base_thickness_m": fa.base_thickness_m, "k_base_w_mk": k_b,
                       "contact_resistance_m2k_w": hs.interface.contact_resistance_m2k_w,
                       "tim_material": tim.name if tim else None,
                       "tim_thickness_m": hs.interface.thickness_m if tim else None, "k_tim_w_mk": k_tim,
                       "h_eff_w_m2k": state["h_eff"], "epsilon": sp.epsilon, "tau": sp.tau, "biot": sp.biot},
            "R_contact_k_w": r_c, "R_tim_k_w": r_tim, "R_base_k_w": sp.r_1d_k_w,
            "R_spreading_k_w": sp.r_spreading_k_w, "within_validity_range": ok, "conductance_w_k": 1.0 / R,
        }

    net.add_conductor(Conductor(f"hs:mount:{hs.id}", src, nid, "conduction", f"{hs.name}: mounting and spreading",
                                mount_eval, nonlinear=True, meta={"heat_sink_id": hs.id}))

    if not internal and env.radiation_enabled:
        eps = hs.emissivity if hs.emissivity is not None else m.emissivity
        if eps:
            a_env = fa.envelope_radiating_area_m2()

            def rad_eval(Ta, Tb, t):
                G = radiation_conductance(eps, a_env, Ta, Tb)
                return G, {"model": "Radiation from heat-sink envelope to surroundings",
                           "formula": "G = eps sigma A_env (Ts^2 + Tsur^2)(Ts + Tsur)",
                           "reference": "Stefan-Boltzmann law; envelope-area approximation",
                           "inputs": {"emissivity": eps, "envelope_area_m2": a_env}, "conductance_w_k": G}

            net.add_conductor(Conductor(f"hs:rad:{hs.id}", nid, "surroundings", "radiation",
                                        f"{hs.name} to surroundings (radiation)", rad_eval, nonlinear=True,
                                        meta={"heat_sink_id": hs.id}))
        else:
            model.issues.append(Issue("warning", "no_emissivity", f"{hs.name}: no emissivity for '{m.name}' and none "
                                      "set on the sink; its radiation is excluded.", None, [hs.id]))
