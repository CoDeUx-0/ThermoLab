// Mirrors backend/thermolab/engine/runner.py result documents.

export interface Issue {
  severity: 'error' | 'warning' | 'info'
  code: string
  message: string
  path: string | null
  refs: string[]
}

export interface EdgeResult {
  id: string
  a: string
  b: string
  kind: string
  label: string
  conductance_w_k: number
  resistance_k_w: number | null
  heat_flow_w: number
  delta_t_k: number
  calc: Record<string, unknown> & {
    model?: string
    formula?: string
    reference?: string
    h_w_m2k?: number
    inputs?: Record<string, unknown>
    notes?: string[]
    within_validity_range?: boolean
    faces?: Record<string, unknown>[]
  }
  meta: Record<string, unknown>
}

export interface NodeResult {
  id: string
  label: string
  kind: string
  temperature_k: number
  heat_w: number
  boundary: boolean
  capacitance_j_k: number
  component_id: string | null
  face: string | null
}

export type LimitStatus = 'ok' | 'approaching' | 'exceeded' | 'not_evaluated' | 'no_limit'

export interface ComponentResult {
  id: string
  name: string
  kind: string
  power_w: number
  case_temperature_k: number
  junction_temperature_k: number | null
  temperature_rise_k: number
  limit_k: number | null
  limit_basis: 'case' | 'junction'
  margin_k: number | null
  status: LimitStatus
  heat_paths: { edge_id: string; label: string; to: string; kind: string; heat_w: number; resistance_k_w: number | null }[]
  biot: number | null
  exposed_area_m2: number
}

export interface SteadyResult {
  type: 'steady'
  status: 'converged' | 'failed'
  engine_version: string
  input_hash: string
  elapsed_s: number
  message?: string
  summary: {
    ambient_temperature_k: number
    air_temperature_k: number
    total_heat_w: number
    heat_removed_w: number
    energy_balance_error: number
    hottest_component_id: string | null
    max_component_temperature_k: number | null
    max_junction_temperature_k: number | null
    components_exceeded: number
    components_approaching: number
  }
  solver: {
    method: string
    nonlinear: boolean
    converged: boolean
    iterations: number
    tolerance_k: number
    max_iterations: number
    relaxation: number
    max_node_residual_w: number
    condition_number: number
    unknowns: number
    conductors: number
    history: { iteration: number; max_delta_k: number; max_residual_w: number }[]
  }
  components: ComponentResult[]
  nodes: NodeResult[]
  edges: EdgeResult[]
  heat_removal: { edge_id: string; label: string; mechanism: string; face: string | null; heat_w: number }[]
  heat_sinks?: HeatSinkResult[]
  airflow?: AirflowResult | Record<string, never>
  issues: Issue[]
  assumptions: string[]
}

export interface HeatSinkResult {
  id: string
  name: string
  mount: string
  base_temperature_k: number
  heat_w: number
  convection_w: number
  radiation_w: number | null
  h_w_m2k: number | null
  regime: string | null
  fin_efficiency: number | null
  overall_efficiency: number | null
  fin_spacing_m: number
  optimum_spacing_m: number | null
  total_area_m2: number
  approach_velocity_m_s: number | null
  channel_velocity_m_s: number | null
  configuration: string
  rayleigh: number | null
  reynolds: number | null
  R_contact_k_w: number
  R_tim_k_w: number
  R_base_k_w: number
  R_spreading_k_w: number
  R_convection_k_w: number | null
  R_sink_to_fluid_k_w: number | null
  within_validity_range: boolean
  notes: string[]
}

export interface AirflowFan {
  id: string
  name: string
  enabled: boolean
  mode: 'manual' | 'curve'
  flow_m3_s: number
  free_air_flow_m3_s?: number
  shutoff_pressure_pa?: number
  pressure_pa?: number
  stalled?: boolean
  curve?: [number, number][]
}

export interface AirflowOk {
  status: 'ok'
  rho_inlet_kg_m3: number
  vent_effective_area_m2: number
  additional_resistance_pa_s2_m6: number
  system_coefficient_pa_s2_m6: number
  total_flow_m3_s: number
  operating_pressure_pa: number
  fans: AirflowFan[]
  notes: string[]
  system_curve: [number, number][]
  fan_curve_combined: [number, number][] | null
  stack: null | { a_in_m2: number; a_out_m2: number; height_m: number; inlets: string[]; outlets: string[] }
  flow_path_defined: boolean
}

export type AirflowAnalysis = AirflowOk | { status: 'failed'; issues: Issue[] }

export type AirflowResult = AirflowOk & {
  stack_flow_m3_s?: number
  stack_heat_w?: number
  fan_ventilation_heat_w?: number
}

export interface TransientSeries {
  node_id: string
  component_id: string | null
  label: string
  role: 'case' | 'junction' | 'air'
  temperature_k: number[]
  final_k: number
  max_k: number
  time_to_limit_s: number | null
  time_to_threshold_s: number | null
}

export interface TransientResult {
  type: 'transient'
  status: 'converged' | 'failed'
  input_hash: string
  elapsed_s: number
  message?: string
  times_s: number[]
  series: TransientSeries[]
  heat_in_w: number[]
  heat_out_w: number[]
  stored_energy_change_j: number
  solver: {
    method: string
    time_step_s: number
    duration_s: number
    steps: number
    output_every_steps: number
    max_picard_iterations: number
    fastest_time_constant_s: number
  }
  issues: Issue[]
  assumptions: string[]
}

export type SpatialModel = 'plate' | 'block'
export type HeatInput = 'volume' | 'left' | 'right' | 'front' | 'back' | 'top' | 'bottom'
export type BlockFace = 'xmin' | 'xmax' | 'ymin' | 'ymax' | 'zmin' | 'zmax'
/** Internal layer of a 3D block, stacked from the heat-input face inward */
export interface LayerSpec {
  name: string; thickness_m: number; k_w_mk: number; heated?: boolean
  /** transient 3D: volumetric heat capacity (J/m³K); absent or null = the component material's */
  rho_cp_j_m3k?: number | null
}
export interface SpatialTarget {
  ref: string; name: string; kind: 'component' | 'heatsink'; thickness_m: number; cutouts?: number
  /** default model, and the models that apply (plate only when the part is thin) */
  model: SpatialModel; models: SpatialModel[]
}

export interface SpatialFootprint {
  name: string
  ref: string
  side?: 'top' | 'bottom'
  /** block model: the face(s) of the part the footprint lies on, rect in that face's plane */
  face?: BlockFace
  faces?: { face: BlockFace; rect_m: [number, number, number, number] }[]
  contact_area_m2: number
  /** heat_flow: the lumped heat flow is imposed; temperature: held at the lumped temperature of that part */
  coupling: 'heat_flow' | 'temperature'
  heat_in_w: number
  lumped_heat_in_w: number
  mean_temperature_k: number
  max_temperature_k: number
  rise_above_plate_mean_k: number
  spreading_resistance_k_w: number | null
  lumped_spreading_k_w: number | null
  rect_m: [number, number, number, number]
}

/** One 2D view of a 3D block field: a cell layer or a section through the hot spot */
export interface SpatialSlice {
  id: 'top' | 'mid' | 'bottom' | 'xz' | 'yz'
  label: string
  plane_axes: [string, string]
  origin_m: [number, number]
  size_m: [number, number]
  cells: [number, number]
  x_m: number[]
  y_m: number[]
  temperature_k: (number | null)[][]
  /** block face this layer lies on (footprints on it are drawn), null for interior layers and sections */
  face: BlockFace | null
  /** cells of this slice inside a cut-out (null in temperature_k) */
  removed_cells?: number
}

export interface SpatialResult {
  type: 'spatial'
  /** absent on results stored before 3D blocks existed (plate) */
  model?: SpatialModel
  cells_3d?: [number, number, number]
  slices?: SpatialSlice[]
  heat_input?: HeatInput | null
  layers?: LayerSpec[]
  heat_area_fraction?: number
  /** heated (die) layer: temperatures, and the lumped junction for comparison */
  heated_layer?: { name: string; max_k: number; mean_k: number; lumped_junction_k: number | null
    /** transient: time of the heated-layer peak and of the lumped junction peak */
    peak_time_s?: number; final_max_k?: number; lumped_junction_peak_time_s?: number | null } | null
  status: 'converged' | 'failed'
  target: string
  name: string
  method: string
  plane_axes: [string, string]
  origin_m: [number, number]
  size_m: [number, number]
  thickness_m: number
  cells: [number, number]
  x_m: number[]
  y_m: number[]
  /** rows = y (ny), columns = x (nx), kelvin; null where the cell is cut out of the part */
  temperature_k: (number | null)[][]
  /** cells removed by component cut-outs (plate model; block model: plan cell columns, removed through z) */
  removed_cells?: number
  stats: {
    min_k: number; max_k: number; mean_k: number; hotspot_m: [number, number]
    hotspot_3d_m?: [number, number, number]; through_thickness_max_k?: number; thinnest_axis?: 'x' | 'y' | 'z'
    lumped_temperature_k: number; mean_minus_lumped_k: number
    energy_balance_error: number; iterations: number; heat_in_w: number
  }
  exchanges: { name: string; heat_out_w: number }[]
  footprints: SpatialFootprint[]
  grid_convergence: { coarse_cells: number[] | null; max_difference_k: number | null; estimated_error_k: number | null }
  assumptions: string[]
  warnings: string[]
  notes: string[]
  base_run_id: string
  input_hash: string
  coupling?: SpatialCoupling
  /** absent = steady. Transient: `temperature_k` and `stats` describe the time of the peak; footprints are
   * TransientFootprint (read them through transientFootprints) */
  analysis?: 'steady' | 'transient'
  time?: { duration_s: number; lumped_step_s: number; field_step_s: number; field_steps: number; lumped_steps: number
    /** adaptive steps around schedule events (absent on older results) */
    field_step_min_s?: number; field_step_max_s?: number; adaptive?: boolean; events_s?: number[]; max_field_steps?: number
    /** 3D block: the field_steps asked for (above max_field_steps it was capped; the result's notes say so) */
    requested_field_steps?: number }
  times_s?: number[]
  series?: { max_k: number[]; mean_k: number[]; min_k: number[]; lumped_k: number[]; power_w: number[]
    /** transient block with a heated layer: its maximum; lumped junction node (when R_jc is given) */
    heated_max_k?: number[]; junction_k?: number[] }
  /** 'u16-base64' (2D plate): frames are EncodedFrame (decode with lib/field decodeFrame); absent: plain frames.
   * 3D block frames carry `slices` (top / mid / bottom layers and the sections through the peak hot spot). */
  frames_encoding?: 'u16-base64'
  frames?: TransientFrame[]
  /** transient block: linear-solver work */
  solver?: { mean_cg_iterations: number | null; max_cg_iterations: number | null; solve_s: number }
  elapsed_s?: number
  time_convergence?: { compared_step_s: number; compared_step_min_s?: number | null; estimated_error_k: number | null; at_time_s?: number | null }
}

export type TransientFrame = { time_s: number; temperature_k?: (number | null)[][]; slices?: Record<SpatialSlice['id'], (number | null)[][]>
  lo_k?: number; scale_k?: number; q?: string }

/** Extra statistics of a transient field (on `stats`). */
export interface TransientFieldStats {
  peak_time_s: number; final_max_k: number; final_mean_k: number; final_lumped_k: number
  max_mean_minus_lumped_k: number; max_deviation_time_s: number
}

export interface TransientFootprint {
  name: string; ref: string; side?: 'top' | 'bottom'; coupling: 'heat_flow' | 'temperature'; contact_area_m2: number
  peak_max_k: number; peak_time_s: number; peak_mean_k: number; final_mean_k: number; mean_k: number[]
  rect_m: [number, number, number, number]
  /** lumped network edge carrying this footprint's heat, its lumped heat into the plate per time, and the
   * least-squares effective spreading resistance over the times it feeds heat (null when it never does) */
  edge_id?: string | null; heat_in_w?: number[]; spreading_resistance_k_w?: number | null; peak_heat_in_w?: number
}

/** Two-way coupling of a transient field (`coupling` when `analysis` is transient and mode is two_way). */
export interface TransientCoupling {
  mode: 'two_way'; analysis: 'transient'; converged: boolean; iterations: number; tolerance: number
  edges: { edge_id: string; label: string; footprint: string; added_resistance_k_w: number
    one_way_peak_heat_w: number | null; coupled_peak_heat_w: number | null }[]
  components: { id: string; name: string; basis: 'junction' | 'case'; network_peak_k: number; network_peak_time_s: number
    coupled_peak_k: number; coupled_peak_time_s: number; delta_k: number; limit_k: number | null
    status: LimitStatus; network_status: LimitStatus }[]
}
export const transientCoupling = (f: SpatialResult) =>
  f.analysis === 'transient' && f.coupling?.mode === 'two_way' ? f.coupling as unknown as TransientCoupling : null

export const transientFootprints = (f: SpatialResult) => f.footprints as unknown as TransientFootprint[]
export const transientStats = (f: SpatialResult) => f.stats as SpatialResult['stats'] & TransientFieldStats

export interface SpatialCoupling {
  mode: 'one_way' | 'two_way'
  converged?: boolean
  iterations?: number
  tolerance?: number
  edges?: { edge_id: string; label: string; added_resistance_k_w: number; lumped_resistance_k_w: number | null
    coupled_resistance_k_w: number | null; lumped_heat_w: number; coupled_heat_w: number }[]
  components?: { id: string; name: string; basis: 'junction' | 'case'; lumped_k: number; coupled_k: number; delta_k: number
    limit_k: number | null; status: LimitStatus; lumped_status: LimitStatus }[]
}

export type CouplingMode = 'one_way' | 'two_way'
export interface SpatialRequest {
  target: string; cells_long: number; k_inplane_w_mk: number | null; coupling?: CouplingMode
  model?: SpatialModel | 'auto'; heat_input?: HeatInput | null
  layers?: LayerSpec[]; heat_area_fraction?: number
  /** 3D block: cell budget the grid fills */
  max_cells?: number | null
  analysis?: 'steady' | 'transient'
  /** transient: most field time steps */
  field_steps?: number
}

export type AnyResult = SteadyResult | TransientResult | SpatialResult

export interface Run<R extends AnyResult = AnyResult> {
  id: string
  project_id: string
  type: 'steady' | 'transient' | 'spatial'
  created_at: string
  label: string
  input_hash: string
  engine_version: string
  result: R
  base_run_id?: string
  request?: SpatialRequest
}

export interface RunSummary {
  id: string
  type: 'steady' | 'transient' | 'spatial'
  label: string
  created_at: string
  input_hash: string
  status: string
  summary?: SteadyResult['summary']
}
