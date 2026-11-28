"""Initial demonstration project (§14 of the product brief).

ALL INPUTS ARE ILLUSTRATIVE ENGINEERING ASSUMPTIONS, NOT MEASURED DATA. Component
powers, junction-to-case resistances and board/standoff resistances are representative
round numbers chosen to exercise the model, not values from a particular datasheet.
"""

from __future__ import annotations

import math

from .model import (
    Component, Connection, Enclosure, Environment, FaceBoundary, Fan, Layer, LayersModel, Project,
    ResistanceModel, TransientConfig, PowerStep, Vec3, FACES,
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
