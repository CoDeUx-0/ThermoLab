"""ThermoLab project document — versioned data contract (schema_version = 2; version-1 documents are
upgraded on load: every field added in version 2 is optional with a neutral default).

Conventions
- All quantities SI: metres, kelvin, watts, kg, J, seconds, m^3/s.
- Coordinate system: origin at the inner cavity corner (left, front, bottom).
  x: left -> right (length), y: front -> back (width), z: bottom -> top (height).
- Component ``position_m`` is the component's minimum corner within the cavity.
- Node references used by thermal connections:
    "component:<id>"  component body (case) node
    "air"             internal air node
    "wall:<face>"     inner surface of an enclosure face
    "heatsink:<id>"   heat-sink base node
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

SCHEMA_VERSION = 2

FaceName = Literal["left", "right", "front", "back", "bottom", "top"]
FACES: tuple[FaceName, ...] = ("left", "right", "front", "back", "bottom", "top")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:10]}"


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Vec3(_Base):
    x: float
    y: float
    z: float


class Material(_Base):
    id: str
    name: str
    category: str = "custom"
    conductivity_w_mk: float
    density_kg_m3: float
    specific_heat_j_kgk: float
    emissivity: float | None = None
    # Optional k(T) table [(T_K, k)], linearly interpolated, used when present.
    conductivity_table: list[tuple[float, float]] | None = None
    basis: Literal["reference", "typical", "user"] = "user"
    source: str = "User-defined"


class FaceBoundary(_Base):
    type: Literal["ambient", "adiabatic", "fixed_temperature"] = "ambient"
    temperature_k: float | None = None  # required for fixed_temperature


def _default_faces() -> dict[str, FaceBoundary]:
    return {f: FaceBoundary() for f in FACES}


class Enclosure(_Base):
    size_m: Vec3  # external dimensions
    wall_thickness_m: float
    material_id: str
    outer_emissivity: float | None = None  # None -> material default
    faces: dict[FaceName, FaceBoundary] = Field(default_factory=_default_faces)


class ConvectionSetting(_Base):
    mode: Literal["correlation", "manual"] = "correlation"
    h_manual_w_m2k: float | None = None


class Environment(_Base):
    ambient_temperature_k: float
    surroundings_temperature_k: float | None = None  # None -> equal to ambient (stated as assumption)
    pressure_pa: float = 101_325.0
    external_air_velocity_m_s: float = 0.0  # 0 -> still air (natural convection only)
    external_convection: ConvectionSetting = Field(default_factory=ConvectionSetting)
    internal_convection: ConvectionSetting = Field(default_factory=ConvectionSetting)
    radiation_enabled: bool = True


class FanCurvePoint(_Base):
    flow_m3_s: float
    pressure_pa: float  # static pressure


class Fan(_Base):
    id: str
    name: str
    enabled: bool = True
    face: FaceName = "left"  # inlet face; defines the internal flow axis
    # manual: operating_airflow_m3_s is the user's installed-flow estimate.
    # curve:  the operating point is computed from the fan curve and the flow-path resistance.
    airflow_mode: Literal["manual", "curve"] = "manual"
    operating_airflow_m3_s: float = 0.0
    curve: list[FanCurvePoint] = Field(default_factory=list)
    curve_density_kg_m3: float = 1.2  # density at which the datasheet curve was measured (standard air)
    rated_free_air_flow_m3_s: float | None = None  # datasheet, informational only
    heat_to_air_w: float = 0.0  # fan motor dissipation entering the internal air
    position_m: Vec3 | None = None  # drawing only
    diameter_m: float = 0.04  # drawing only


ComponentKind = Literal["cpu", "gpu", "vrm", "transistor", "battery", "pcb", "heatsink", "generic"]


class Cutout(_Base):
    """Opening through a component along z (mounting hole, slot, notch, cut corner). Position is the centre,
    measured from the component's minimum corner (x from its left edge, y from its front edge). A circle uses
    ``width_m`` as its diameter. A cut-out may extend past the outline (notch, cut corner)."""
    shape: Literal["rect", "circle"] = "rect"
    center_x_m: float
    center_y_m: float
    width_m: float
    height_m: float = 0.0  # rect only


class Component(_Base):
    id: str
    name: str
    kind: ComponentKind = "generic"
    material_id: str
    position_m: Vec3
    size_m: Vec3
    power_w: float = 0.0
    junction_to_case_k_w: float | None = None  # if set, a junction node is modelled
    temperature_limit_k: float | None = None
    limit_basis: Literal["case", "junction"] = "case"
    cutouts: list[Cutout] = Field(default_factory=list)  # through-thickness openings (plates and boards)


class Vent(_Base):
    """Opening in an enclosure face. In-plane spans: width along the first in-plane axis
    (y for left/right, x otherwise) and height along the second (z for side faces, y for top/bottom)."""
    id: str
    name: str
    face: FaceName
    center_m: Vec3 | None = None  # centre in cavity coordinates (normal coordinate ignored); None -> face centre
    width_m: float
    height_m: float
    free_area_ratio: float = 1.0  # open fraction (perforated grille ~0.3-0.6; plain opening 1.0)
    discharge_coefficient: float = 0.61  # sharp-edged orifice


class AirflowConfig(_Base):
    additional_resistance_pa_s2_m6: float = 0.0  # K in dp = K Q^2 (filters, internal obstructions)
    stack_ventilation: bool = True  # buoyancy-driven flow through vents when no fan moves air


class HeatSinkInterface(_Base):
    material_id: str | None = None  # thermal interface material (pad / grease); None -> no layer
    thickness_m: float = 0.0
    contact_resistance_m2k_w: float = 0.0


class HeatSink(_Base):
    """Plate-fin heat sink. ``mount``: "component:<id>" (base centred on the component's top face,
    fins up into the internal air) or "wall:<face>" (on the outer surface, fins out into ambient)."""
    id: str
    name: str
    mount: str
    material_id: str
    length_m: float  # along the fins / channels
    width_m: float  # across the fins
    base_thickness_m: float
    fin_count: int
    fin_height_m: float
    fin_thickness_m: float
    fin_direction: Literal["x", "y", "z"] = "x"  # axis along which the channels run
    center_m: Vec3 | None = None  # wall mount: base centre (normal coordinate ignored); None -> face centre
    interface: HeatSinkInterface = Field(default_factory=HeatSinkInterface)
    emissivity: float | None = None  # external radiation (wall mount); None -> material value
    flow: Literal["auto", "manual"] = "auto"
    approach_velocity_m_s: float | None = None  # manual: approach velocity along the channels
    ducted: bool = False  # all approach flow is forced through the channels (no bypass)


class Layer(_Base):
    material_id: str
    thickness_m: float


class ResistanceModel(_Base):
    type: Literal["resistance"] = "resistance"
    resistance_k_w: float
    note: str = ""


class LayersModel(_Base):
    type: Literal["layers"] = "layers"
    area_m2: float
    layers: list[Layer]
    contact_resistance_m2k_w: float = 0.0  # total areal contact resistance added in series


class HeatPipeModel(_Base):
    type: Literal["heat_pipe"] = "heat_pipe"
    resistance_k_w: float  # vendor end-to-end resistance at the operating orientation
    max_heat_w: float | None = None  # vendor transport limit Q_max at the operating orientation
    note: str = ""


ConnectionModel = Annotated[ResistanceModel | LayersModel | HeatPipeModel, Field(discriminator="type")]


class Connection(_Base):
    id: str
    name: str
    a: str
    b: str
    model: ConnectionModel


class SolverConfig(_Base):
    tolerance_k: float = 1e-6
    max_iterations: int = 200
    relaxation: float = 1.0


class PowerStep(_Base):
    time_s: float
    power_w: float


class FanStep(_Base):
    time_s: float
    enabled: bool


class TransientConfig(_Base):
    duration_s: float = 3600.0
    time_step_s: float = 5.0
    initial_temperature_k: float | None = None  # None -> ambient
    power_schedules: dict[str, list[PowerStep]] = Field(default_factory=dict)  # component id -> steps
    fan_schedules: dict[str, list[FanStep]] = Field(default_factory=dict)  # fan id -> steps
    threshold_k: float | None = None  # report time-to-reach for each component


class Project(_Base):
    schema_version: Literal[1, 2] = SCHEMA_VERSION
    id: str = Field(default_factory=lambda: new_id("prj"))
    name: str
    description: str = ""
    created_at: str = Field(default_factory=_now)
    updated_at: str = Field(default_factory=_now)
    archived: bool = False
    illustrative: bool = False  # inputs are illustrative assumptions, not measured data
    enclosure: Enclosure
    environment: Environment
    components: list[Component] = Field(default_factory=list)
    connections: list[Connection] = Field(default_factory=list)
    fans: list[Fan] = Field(default_factory=list)
    vents: list[Vent] = Field(default_factory=list)
    heat_sinks: list[HeatSink] = Field(default_factory=list)
    airflow: AirflowConfig = Field(default_factory=AirflowConfig)
    custom_materials: list[Material] = Field(default_factory=list)
    solver: SolverConfig = Field(default_factory=SolverConfig)
    transient: TransientConfig = Field(default_factory=TransientConfig)

    @field_validator("schema_version", mode="after")
    @classmethod
    def _upgrade(cls, v: int) -> int:
        return SCHEMA_VERSION  # v1 -> v2 is purely additive
