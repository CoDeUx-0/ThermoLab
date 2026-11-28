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

export interface SpatialTarget { ref: string; name: string; kind: 'component' | 'heatsink'; thickness_m: number }

export interface SpatialFootprint {
  name: string
  ref: string
  side: 'top' | 'bottom'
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

export interface SpatialResult {
  type: 'spatial'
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
  /** rows = y (ny), columns = x (nx), kelvin */
  temperature_k: number[][]
  stats: {
    min_k: number; max_k: number; mean_k: number; hotspot_m: [number, number]
    lumped_temperature_k: number; mean_minus_lumped_k: number
    energy_balance_error: number; iterations: number; heat_in_w: number
  }
  exchanges: { name: string; heat_out_w: number }[]
  footprints: SpatialFootprint[]
  grid_convergence: { coarse_cells: [number, number] | null; max_difference_k: number | null; estimated_error_k: number | null }
  assumptions: string[]
  warnings: string[]
  notes: string[]
  base_run_id: string
  input_hash: string
  coupling?: SpatialCoupling
}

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
export interface SpatialRequest { target: string; cells_long: number; k_inplane_w_mk: number | null; coupling?: CouplingMode }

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
