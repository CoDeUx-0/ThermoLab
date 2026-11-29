import type { Material, Project, ProjectSummary } from '../types/project'
import type { AirflowAnalysis, Run, RunSummary, SpatialRequest, SpatialResult, SpatialTarget } from '../types/results'

export class ApiError extends Error {
  status: number
  detail: unknown
  constructor(status: number, message: string, detail?: unknown) {
    super(message)
    this.status = status
    this.detail = detail
  }
}

/** Background transient-field solve (POST /spatial/jobs). `progress` (0..1, never decreasing, for the bar) and
 * `work_fraction` (the engine's latest estimate of the share of the work done: lumped and field steps weighted by
 * their measured cost and, for two-way coupling, rounds done of rounds expected; it can step back when the engine
 * expects more rounds) are shares of the computing work, not of simulated time. */
export interface SpatialJob {
  job_id: string
  project_id: string
  status: 'queued' | 'running' | 'done' | 'failed' | 'cancelled'
  progress: number
  work_fraction: number
  /** two-way coupling only: the current round and the rounds expected (an estimate, revised after each round) */
  round: number | null
  rounds_expected: number | null
  phase: string
  elapsed_s: number
  cancel_requested: boolean
  error: string | null
  run: Run<SpatialResult> | null
}

async function req<T>(method: string, url: string, body?: unknown): Promise<T> {
  let res: Response
  try {
    res = await fetch(url, {
      method,
      headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    })
  } catch {
    throw new ApiError(0, 'Cannot reach the ThermoLab engine server. Is the backend running on port 8000?')
  }
  if (!res.ok) {
    let detail: unknown = undefined
    try { detail = await res.json() } catch { /* not json */ }
    const msg = typeof (detail as { detail?: unknown })?.detail === 'string'
      ? (detail as { detail: string }).detail
      : `Request failed (${res.status})`
    throw new ApiError(res.status, msg, detail)
  }
  return res.json() as Promise<T>
}

export const api = {
  health: () => req<{ status: string; engine_version: string }>('GET', '/api/health'),
  materials: () => req<Material[]>('GET', '/api/materials'),
  listProjects: (includeArchived = false, q = '') =>
    req<ProjectSummary[]>('GET', `/api/projects?include_archived=${includeArchived}${q ? `&q=${encodeURIComponent(q)}` : ''}`),
  createProject: (name: string, template: 'blank' | 'demo' | 'demo_advanced') => req<Project>('POST', '/api/projects', { name, template }),
  getProject: (id: string) => req<Project>('GET', `/api/projects/${id}`),
  saveProject: (p: Project) => req<{ updated_at: string; input_hash: string }>('PUT', `/api/projects/${p.id}`, p),
  patchProject: (id: string, patch: { name?: string; archived?: boolean; description?: string }) =>
    req<ProjectSummary>('PATCH', `/api/projects/${id}`, patch),
  duplicateProject: (id: string) => req<ProjectSummary>('POST', `/api/projects/${id}/duplicate`),
  listRuns: (id: string) => req<RunSummary[]>('GET', `/api/projects/${id}/runs`),
  getRun: (id: string, runId: string) => req<Run>('GET', `/api/projects/${id}/runs/${runId}`),
  createRun: (id: string, type: 'steady' | 'transient') => req<Run>('POST', `/api/projects/${id}/runs`, { type }),
  airflow: (p: Project) => req<AirflowAnalysis>('POST', '/api/airflow', p),
  spatialTargets: (id: string) => req<SpatialTarget[]>('GET', `/api/projects/${id}/spatial/targets`),
  createSpatial: (id: string, body: SpatialRequest) => req<Run<SpatialResult>>('POST', `/api/projects/${id}/spatial`, body),
  startSpatialJob: (id: string, body: SpatialRequest) =>
    req<{ job_id: string; status: SpatialJob['status'] }>('POST', `/api/projects/${id}/spatial/jobs`, body),
  getSpatialJob: (id: string, jobId: string) => req<SpatialJob>('GET', `/api/projects/${id}/spatial/jobs/${jobId}`),
  cancelSpatialJob: (id: string, jobId: string) => req<SpatialJob>('DELETE', `/api/projects/${id}/spatial/jobs/${jobId}`),
  /** spatialId: a steady field solved from runId; transientSpatialId: a transient field solved from transientId. */
  reportUrl: (id: string, runId: string, transientId?: string, spatialId?: string, transientSpatialId?: string) => {
    const q = new URLSearchParams()
    if (transientId) q.set('transient', transientId)
    if (spatialId) q.set('spatial', spatialId)
    if (transientId && transientSpatialId) q.set('transient_spatial', transientSpatialId)
    const s = q.toString()
    return `/api/projects/${id}/runs/${runId}/report${s ? `?${s}` : ''}`
  },
}
