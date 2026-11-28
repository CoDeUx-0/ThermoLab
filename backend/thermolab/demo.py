"""Initial demonstration project (§14 of the product brief).

ALL INPUTS ARE ILLUSTRATIVE ENGINEERING ASSUMPTIONS, NOT MEASURED DATA. Component
powers, junction-to-case resistances and board/standoff resistances are representative
round numbers chosen to exercise the model, not values from a particular datasheet.
"""

from __future__ import annotations

import math

from .model import (
    Component, Connection, Enclosure, Environment, FaceBoundary, Fan, FanCurvePoint, FanStep, HeatSink,
    HeatSinkInterface, Layer, LayersModel, Project, ResistanceModel, TransientConfig, PowerStep, Vec3, Vent, FACES,
)

C = 273.15
MM = 1e-3
CFM = 0.000471947  # m^3/s per ft^3/min


def demo_project(name: str = "Demo — Embedded controller enclosure") -> Project:
    faces = {f: FaceBoundary() for f in FACES}
    faces["bottom"] = FaceBoundary(type="adiabatic")  # rests on an insulating bench surface (assumption)

    standoff_area = 4 * math.pi * (2.5 * MM) ** 2  # four M3 standoffs, 5 mm diameter
    return Project(
        name=name,
        description="Sealed aluminium enclosure with a CPU, voltage regulator and power transistor, cooled by a "
                    "40 mm fan. All inputs are illustrative engineering assumptions, not measured values.",
        illustrative=True,
        enclosure=Enclosure(
            size_m=Vec3(x=220 * MM, y=160 * MM, z=60 * MM),
            wall_thickness_m=2 * MM,
            material_id="al-6061-t6",
            faces=faces,
        ),
        environment=Environment(ambient_temperature_k=25 + C),
        components=[
            Component(id="pcb", name="Main PCB", kind="pcb", material_id="pcb-effective",
                      position_m=Vec3(x=18 * MM, y=13 * MM, z=10 * MM), size_m=Vec3(x=180 * MM, y=130 * MM, z=1.6 * MM),
                      power_w=0.0, temperature_limit_k=105 + C, limit_basis="case"),
            Component(id="cpu", name="CPU", kind="cpu", material_id="mold-compound",
                      position_m=Vec3(x=55 * MM, y=50 * MM, z=11.6 * MM), size_m=Vec3(x=35 * MM, y=35 * MM, z=2.5 * MM),
                      power_w=12.0, junction_to_case_k_w=0.5, temperature_limit_k=100 + C, limit_basis="junction"),
            Component(id="vrm", name="Voltage regulator", kind="vrm", material_id="mold-compound",
                      position_m=Vec3(x=110 * MM, y=55 * MM, z=11.6 * MM), size_m=Vec3(x=12 * MM, y=12 * MM, z=1.5 * MM),
                      power_w=2.5, junction_to_case_k_w=2.0, temperature_limit_k=125 + C, limit_basis="junction"),
            Component(id="q1", name="Power transistor", kind="transistor", material_id="mold-compound",
                      position_m=Vec3(x=211.0 * MM, y=70 * MM, z=20 * MM), size_m=Vec3(x=4.5 * MM, y=10 * MM, z=15 * MM),
                      power_w=6.0, junction_to_case_k_w=1.5, temperature_limit_k=150 + C, limit_basis="junction"),
        ],
        connections=[
            Connection(id="c_cpu_pcb", name="CPU to PCB (solder + vias)", a="component:cpu", b="component:pcb",
                       model=ResistanceModel(resistance_k_w=2.0, note="Illustrative board-attach resistance")),
            Connection(id="c_vrm_pcb", name="VRM to PCB (exposed pad)", a="component:vrm", b="component:pcb",
                       model=ResistanceModel(resistance_k_w=6.0, note="Illustrative exposed-pad resistance")),
            Connection(id="c_pcb_floor", name="PCB standoffs to floor", a="component:pcb", b="wall:bottom",
                       model=LayersModel(area_m2=standoff_area,
                                         layers=[Layer(material_id="al-6061-t6", thickness_m=10 * MM)],
                                         contact_resistance_m2k_w=1e-4)),
            Connection(id="c_q1_wall", name="Transistor tab to wall (gap pad)", a="component:q1", b="wall:right",
                       model=LayersModel(area_m2=10 * MM * 15 * MM,
                                         layers=[Layer(material_id="tim-pad", thickness_m=0.5 * MM)])),
        ],
        fans=[
            Fan(id="fan1", name="40 mm fan", face="left", enabled=True,
                operating_airflow_m3_s=2.0 * CFM, rated_free_air_flow_m3_s=5.0 * CFM, heat_to_air_w=0.5,
                position_m=Vec3(x=0, y=80 * MM, z=30 * MM), diameter_m=40 * MM),
        ],
        transient=TransientConfig(
            duration_s=5400.0, time_step_s=1.0,
            power_schedules={"cpu": [PowerStep(time_s=0, power_w=12.0), PowerStep(time_s=2700, power_w=4.0)]},
            threshold_k=80 + C,
        ),
    )


def advanced_cooling_project(name: str = "Demo — Vented enclosure with heat sinks") -> Project:
    """Phase 4 demonstration: fan curve + vents, a CPU heat sink, an external wall heat sink and a
    fan-failure transient (natural/stack ventilation takes over). ALL INPUTS ARE ILLUSTRATIVE:
    the fan curve is a representative shape for a 40 mm axial fan, not a specific product."""
    faces = {f: FaceBoundary() for f in FACES}
    faces["bottom"] = FaceBoundary(type="adiabatic")
    standoff_area = 4 * math.pi * (2.5 * MM) ** 2
    curve = [(0.0, 28.0), (2.0, 22.0), (4.0, 15.0), (6.0, 7.0), (8.0, 0.0)]  # CFM, Pa (illustrative)
    return Project(
        name=name,
        description="Aluminium enclosure with a 20 W CPU under a plate-fin heat sink, a power transistor bolted to "
                    "the right wall behind an external heat sink, a 40 mm fan modelled by its curve, and two vent "
                    "grilles. The transient switches the fan off at 30 min (fan failure). All inputs are "
                    "illustrative engineering assumptions, not measured values.",
        illustrative=True,
        enclosure=Enclosure(size_m=Vec3(x=220 * MM, y=160 * MM, z=60 * MM), wall_thickness_m=2 * MM,
                            material_id="al-6061-t6", faces=faces),
        environment=Environment(ambient_temperature_k=25 + C),
        components=[
            Component(id="pcb", name="Main PCB", kind="pcb", material_id="pcb-effective",
                      position_m=Vec3(x=18 * MM, y=13 * MM, z=10 * MM), size_m=Vec3(x=180 * MM, y=130 * MM, z=1.6 * MM),
                      power_w=0.0, temperature_limit_k=105 + C, limit_basis="case"),
            Component(id="cpu", name="CPU", kind="cpu", material_id="mold-compound",
                      position_m=Vec3(x=55 * MM, y=60 * MM, z=11.6 * MM), size_m=Vec3(x=35 * MM, y=35 * MM, z=2.5 * MM),
                      power_w=20.0, junction_to_case_k_w=0.4, temperature_limit_k=100 + C, limit_basis="junction"),
            Component(id="vrm", name="Voltage regulator", kind="vrm", material_id="mold-compound",
                      position_m=Vec3(x=130 * MM, y=30 * MM, z=11.6 * MM), size_m=Vec3(x=12 * MM, y=12 * MM, z=1.5 * MM),
                      power_w=4.0, junction_to_case_k_w=2.0, temperature_limit_k=125 + C, limit_basis="junction"),
            Component(id="q1", name="Power transistor", kind="transistor", material_id="mold-compound",
                      position_m=Vec3(x=211.0 * MM, y=70 * MM, z=20 * MM), size_m=Vec3(x=4.5 * MM, y=10 * MM, z=15 * MM),
                      power_w=8.0, junction_to_case_k_w=1.5, temperature_limit_k=150 + C, limit_basis="junction"),
        ],
        connections=[
            Connection(id="c_cpu_pcb", name="CPU to PCB (solder + vias)", a="component:cpu", b="component:pcb",
                       model=ResistanceModel(resistance_k_w=2.0, note="Illustrative board-attach resistance")),
            Connection(id="c_vrm_pcb", name="VRM to PCB (exposed pad)", a="component:vrm", b="component:pcb",
                       model=ResistanceModel(resistance_k_w=6.0, note="Illustrative exposed-pad resistance")),
            Connection(id="c_pcb_floor", name="PCB standoffs to floor", a="component:pcb", b="wall:bottom",
                       model=LayersModel(area_m2=standoff_area, layers=[Layer(material_id="al-6061-t6", thickness_m=10 * MM)],
                                         contact_resistance_m2k_w=1e-4)),
            Connection(id="c_q1_wall", name="Transistor tab to wall (gap pad)", a="component:q1", b="wall:right",
                       model=LayersModel(area_m2=10 * MM * 15 * MM, layers=[Layer(material_id="tim-pad", thickness_m=0.5 * MM)])),
        ],
        fans=[
            Fan(id="fan1", name="40 mm fan", face="left", enabled=True, airflow_mode="curve",
                curve=[FanCurvePoint(flow_m3_s=q * CFM, pressure_pa=p) for q, p in curve], curve_density_kg_m3=1.2,
                rated_free_air_flow_m3_s=8.0 * CFM, heat_to_air_w=0.6,
                position_m=Vec3(x=0, y=80 * MM, z=30 * MM), diameter_m=40 * MM),
        ],
        vents=[
            Vent(id="v_in", name="Lower inlet grille", face="left", center_m=Vec3(x=0, y=35 * MM, z=8 * MM),
                 width_m=60 * MM, height_m=10 * MM, free_area_ratio=0.6),
            Vent(id="v_out", name="Upper outlet grille", face="right", center_m=Vec3(x=0, y=118 * MM, z=46 * MM),
                 width_m=60 * MM, height_m=12 * MM, free_area_ratio=0.6),
        ],
        heat_sinks=[
            HeatSink(id="hs_cpu", name="CPU heat sink", mount="component:cpu", material_id="al-6061-t6",
                     length_m=50 * MM, width_m=50 * MM, base_thickness_m=4 * MM, fin_count=12, fin_height_m=20 * MM,
                     fin_thickness_m=1.0 * MM, fin_direction="x",
                     interface=HeatSinkInterface(material_id="tim-grease", thickness_m=0.05 * MM)),
            HeatSink(id="hs_wall", name="External wall heat sink", mount="wall:right", material_id="al-6061-anodised",
                     length_m=40 * MM, width_m=50 * MM, base_thickness_m=3 * MM, fin_count=6, fin_height_m=15 * MM,
                     fin_thickness_m=1.5 * MM, fin_direction="z", center_m=Vec3(x=0, y=75 * MM, z=28 * MM),
                     interface=HeatSinkInterface(material_id="tim-grease", thickness_m=0.05 * MM)),
        ],
        transient=TransientConfig(
            duration_s=3600.0, time_step_s=1.0,
            fan_schedules={"fan1": [FanStep(time_s=0, enabled=True), FanStep(time_s=1800, enabled=False)]},
            threshold_k=90 + C,
        ),
    )
