// Mirrors backend/thermolab/model.py (schema_version 2). All values SI.

export type FaceName = 'left' | 'right' | 'front' | 'back' | 'bottom' | 'top'
export const FACES: FaceName[] = ['left', 'right', 'front', 'back', 'bottom', 'top']

export interface Vec3 { x: number; y: number; z: number }

export interface Material {
  id: string
  name: string
  category: string
  conductivity_w_mk: number
  density_kg_m3: number
  specific_heat_j_kgk: number
  emissivity: number | null
  conductivity_table: [number, number][] | null
  basis: 'reference' | 'typical' | 'user'
  source: string
}

export interface FaceBoundary { type: 'ambient' | 'adiabatic' | 'fixed_temperature'; temperature_k: number | null }

export interface Enclosure {
  size_m: Vec3
  wall_thickness_m: number
  material_id: string
  outer_emissivity: number | null
  faces: Record<FaceName, FaceBoundary>
}

export interface ConvectionSetting { mode: 'correlation' | 'manual'; h_manual_w_m2k: number | null }

export interface Environment {
  ambient_temperature_k: number
  surroundings_temperature_k: number | null
  pressure_pa: number
  external_air_velocity_m_s: number
  external_convection: ConvectionSetting
  internal_convection: ConvectionSetting
  radiation_enabled: boolean
}

export interface FanCurvePoint { flow_m3_s: number; pressure_pa: number }

export interface Fan {
  id: string
  name: string
  enabled: boolean
  face: FaceName
  airflow_mode: 'manual' | 'curve'
  operating_airflow_m3_s: number
  curve: FanCurvePoint[]
  curve_density_kg_m3: number
  rated_free_air_flow_m3_s: number | null
  heat_to_air_w: number
  position_m: Vec3 | null
  diameter_m: number
}

export type ComponentKind = 'cpu' | 'gpu' | 'vrm' | 'transistor' | 'battery' | 'pcb' | 'heatsink' | 'generic'

export interface Component {
  id: string
  name: string
  kind: ComponentKind
  material_id: string
  position_m: Vec3
  size_m: Vec3
  power_w: number
  junction_to_case_k_w: number | null
  temperature_limit_k: number | null
  limit_basis: 'case' | 'junction'
  /** through-thickness openings; centre measured from the component's min corner (x from left, y from front) */
  cutouts?: Cutout[]
}

/** Rectangle (width x height) or circle (width = diameter), through the component along z. May extend past
 * the outline (notch, cut corner). */
export interface Cutout { shape: 'rect' | 'circle'; center_x_m: number; center_y_m: number; width_m: number; height_m: number }

export interface Layer { material_id: string; thickness_m: number }
export type ConnectionModel =
  | { type: 'resistance'; resistance_k_w: number; note: string }
  | { type: 'layers'; area_m2: number; layers: Layer[]; contact_resistance_m2k_w: number }
  | { type: 'heat_pipe'; resistance_k_w: number; max_heat_w: number | null; note: string }

/** Opening in a wall. width is along the face's first in-plane axis (y for left/right, x otherwise);
 *  height along the second (z for side faces, y for top/bottom). centre is in cavity coordinates. */
export interface Vent {
  id: string
  name: string
  face: FaceName
  center_m: Vec3 | null
  width_m: number
  height_m: number
  free_area_ratio: number
  discharge_coefficient: number
}

export interface AirflowConfig { additional_resistance_pa_s2_m6: number; stack_ventilation: boolean }

export interface HeatSinkInterface { material_id: string | null; thickness_m: number; contact_resistance_m2k_w: number }

export interface HeatSink {
  id: string
  name: string
  mount: string // "component:<id>" | "wall:<face>"
  material_id: string
  length_m: number // along the fin channels
  width_m: number // across the fins
  base_thickness_m: number
  fin_count: number
  fin_height_m: number
  fin_thickness_m: number
  fin_direction: 'x' | 'y' | 'z'
  center_m: Vec3 | null // wall-mounted sinks: centre on the face (cavity coordinates)
  interface: HeatSinkInterface
  emissivity: number | null
  flow: 'auto' | 'manual'
  approach_velocity_m_s: number | null
  ducted: boolean
}

export interface Connection { id: string; name: string; a: string; b: string; model: ConnectionModel }

export interface SolverConfig { tolerance_k: number; max_iterations: number; relaxation: number }

export interface TransientConfig {
  duration_s: number
  time_step_s: number
  initial_temperature_k: number | null
  power_schedules: Record<string, { time_s: number; power_w: number }[]>
  fan_schedules: Record<string, { time_s: number; enabled: boolean }[]>
  threshold_k: number | null
}

export interface Project {
  schema_version: 1 | 2
  id: string
  name: string
  description: string
  created_at: string
  updated_at: string
  archived: boolean
  illustrative: boolean
  enclosure: Enclosure
  environment: Environment
  components: Component[]
  connections: Connection[]
  fans: Fan[]
  vents: Vent[]
  heat_sinks: HeatSink[]
  airflow: AirflowConfig
  custom_materials: Material[]
  solver: SolverConfig
  transient: TransientConfig
}

export interface ProjectSummary {
  id: string
  name: string
  description: string
  created_at: string
  updated_at: string
  archived: boolean
  illustrative: boolean
  component_count: number
  total_power_w: number
  thumbnail: {
    enclosure: Vec3
    wall_m: number
    components: { kind: ComponentKind; x: number; y: number; sx: number; sy: number; z: number }[]
  }
  run_count: number
  last_steady: null | { status: string; created_at: string; max_component_temperature_k: number | null; stale: boolean }
}
