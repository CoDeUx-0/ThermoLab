import { create } from 'zustand'
import { api, ApiError, type SpatialJob } from '../api/client'
import type { Material, Project } from '../types/project'
import type { Run, RunSummary, SpatialRequest, SpatialResult, SteadyResult, TransientResult } from '../types/results'

export type Mode = 'design' | 'simulate' | 'analyze'
export type CanvasView = 'top' | 'front' | 'side' | '3d'
export type Selection =
  | { type: 'none' }
  | { type: 'enclosure' }
  | { type: 'environment' }
  | { type: 'component'; id: string }
  | { type: 'connection'; id: string }
  | { type: 'fan'; id: string }
  | { type: 'vent'; id: string }
  | { type: 'heatsink'; id: string }
  | { type: 'material'; id: string }

export type SaveState = 'saved' | 'dirty' | 'saving' | 'error'
const HISTORY_LIMIT = 100

interface WorkspaceState {
  project: Project | null
  loadError: string | null
  library: Material[]
  past: Project[]
  future: Project[]
  revision: number
  savedRevision: number
  saveState: SaveState
  saveError: string | null
  serverHash: string | null
  selection: Selection
  mode: Mode
  runs: RunSummary[]
  steady: Run<SteadyResult> | null
  transient: Run<TransientResult> | null
  spatial: Run<SpatialResult> | null
  spatialRunning: boolean
  spatialError: string | null
  /** transient fields solve as a background job: its live progress (null when no job is running) */
  spatialJob: SpatialJobState | null
  /** one-line outcome that is not an error (e.g. a cancelled solve) */
  spatialNotice: string | null
  /** show the spatial field on the canvas plate it belongs to (results mode, top view) */
  fieldOverlay: boolean
  compareId: string | null
  compareRun: Run<SteadyResult> | null
  running: null | 'steady' | 'transient'
  runError: string | null
  showResults: boolean
  canvasView: CanvasView

  open: (id: string) => Promise<void>
  close: () => void
  update: (mutate: (draft: Project) => void, opts?: { history?: boolean }) => void
  beginGesture: () => void
  undo: () => void
  redo: () => void
  save: () => Promise<void>
  select: (s: Selection) => void
  setMode: (m: Mode) => void
  run: (type: 'steady' | 'transient') => Promise<void>
  runSpatial: (req: SpatialRequest) => Promise<void>
  cancelSpatial: () => Promise<void>
  setFieldOverlay: (v: boolean) => void
  loadRun: (id: string) => Promise<void>
  setCompare: (id: string | null) => Promise<void>
  setShowResults: (v: boolean) => void
  setCanvasView: (v: CanvasView) => void
}

export interface SpatialJobState {
  projectId: string
  jobId: string
  status: SpatialJob['status']
  progress: number
  workFraction: number
  round: number | null
  roundsExpected: number | null
  phase: string
  elapsedS: number
  cancelling: boolean
}

const POLL_MS = 400
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

/** Leaving a project (open another, close) stops polling and cancels its running field job: nobody is watching
 * it, and it would hold a solver worker. Nothing is stored for a cancelled job. */
function abandonJob(job: Pick<SpatialJobState, 'projectId' | 'jobId'> | null) {
  if (job) api.cancelSpatialJob(job.projectId, job.jobId).catch(() => { /* best effort */ })
}

const clone = <T,>(v: T): T => structuredClone(v)

export const useWS = create<WorkspaceState>((set, get) => ({
  project: null,
  loadError: null,
  library: [],
  past: [],
  future: [],
  revision: 0,
  savedRevision: 0,
  saveState: 'saved',
  saveError: null,
  serverHash: null,
  selection: { type: 'none' },
  mode: 'design',
  runs: [],
  steady: null,
  transient: null,
  spatial: null,
  spatialRunning: false,
  spatialError: null,
  spatialJob: null,
  spatialNotice: null,
  fieldOverlay: true,
  compareId: null,
  compareRun: null,
  running: null,
  runError: null,
  showResults: true,
  canvasView: 'top',

  open: async (id) => {
    abandonJob(get().spatialJob)
    set({ project: null, loadError: null, past: [], future: [], runs: [], steady: null, transient: null, spatial: null, spatialError: null,
      spatialJob: null, spatialRunning: false, spatialNotice: null,
      compareId: null, compareRun: null, selection: { type: 'none' }, revision: 0, savedRevision: 0,
      saveState: 'saved', runError: null, serverHash: null })
    try {
      const [project, library, runs, hash] = await Promise.all([
        api.getProject(id), get().library.length ? Promise.resolve(get().library) : api.materials(),
        api.listRuns(id), fetch(`/api/projects/${id}/hash`).then((r) => r.json() as Promise<{ input_hash: string }>),
      ])
      set({ project, library, runs, serverHash: hash.input_hash })
      const lastSteady = runs.find((r) => r.type === 'steady')
      const lastTransient = runs.find((r) => r.type === 'transient')
      const lastSpatial = runs.find((r) => r.type === 'spatial')
      const [s, t, f] = await Promise.all([
        lastSteady ? api.getRun(id, lastSteady.id) : null,
        lastTransient ? api.getRun(id, lastTransient.id) : null,
        lastSpatial ? api.getRun(id, lastSpatial.id) : null,
      ])
      set({ steady: s as Run<SteadyResult> | null, transient: t as Run<TransientResult> | null, spatial: f as Run<SpatialResult> | null })
    } catch (e) {
      set({ loadError: e instanceof Error ? e.message : String(e) })
    }
  },

  close: () => {
    abandonJob(get().spatialJob)
    set({ project: null, spatialJob: null, spatialRunning: false })
  },

  update: (mutate, opts = {}) => {
    const { project, past, revision } = get()
    if (!project) return
    const next = clone(project)
    mutate(next)
    const history = opts.history ?? true
    set({
      project: next,
      past: history ? [...past, project].slice(-HISTORY_LIMIT) : past,
      future: history ? [] : get().future,
      revision: revision + 1,
      saveState: 'dirty',
    })
  },

  beginGesture: () => {
    const { project, past } = get()
    if (project) set({ past: [...past, project].slice(-HISTORY_LIMIT), future: [] })
  },

  undo: () => {
    const { past, project, future, revision } = get()
    if (!past.length || !project) return
    set({ project: past[past.length - 1], past: past.slice(0, -1), future: [project, ...future],
      revision: revision + 1, saveState: 'dirty' })
  },

  redo: () => {
    const { past, project, future, revision } = get()
    if (!future.length || !project) return
    set({ project: future[0], future: future.slice(1), past: [...past, project], revision: revision + 1, saveState: 'dirty' })
  },

  save: async () => {
    const { project, revision, saveState } = get()
    if (!project || saveState === 'saving') return
    if (get().savedRevision === revision) { set({ saveState: 'saved' }); return }
    set({ saveState: 'saving', saveError: null })
    try {
      const r = await api.saveProject(project)
      const stillCurrent = get().revision === revision
      set((s) => ({
        savedRevision: revision,
        serverHash: r.input_hash,
        saveState: stillCurrent ? 'saved' : 'dirty',
        project: s.project ? { ...s.project, updated_at: r.updated_at } : s.project,
      }))
    } catch (e) {
      let msg = e instanceof Error ? e.message : String(e)
      if (e instanceof ApiError && e.status === 422) msg = 'The document failed schema validation and was not saved.'
      set({ saveState: 'error', saveError: msg })
    }
  },

  select: (selection) => set({ selection }),
  setMode: (mode) => set({ mode }),
  setShowResults: (showResults) => set({ showResults }),
  setCanvasView: (canvasView) => set({ canvasView }),

  run: async (type) => {
    const { project } = get()
    if (!project || get().running) return
    set({ running: type, runError: null })
    try {
      await get().save()
      if (get().saveState === 'error') throw new Error(get().saveError ?? 'Save failed')
      const run = await api.createRun(project.id, type)
      const runs = await api.listRuns(project.id)
      if (type === 'steady') set({ steady: run as Run<SteadyResult>, runs })
      else set({ transient: run as Run<TransientResult>, runs })
    } catch (e) {
      set({ runError: e instanceof Error ? e.message : String(e) })
    } finally {
      set({ running: null })
    }
  },

  runSpatial: async (req) => {
    const { project } = get()
    if (!project || get().spatialRunning) return
    const pid = project.id
    set({ spatialRunning: true, spatialError: null, spatialNotice: null })
    let jobId: string | null = null
    const mine = () => get().project?.id === pid && (jobId === null || get().spatialJob?.jobId === jobId)
    try {
      await get().save()
      if (get().saveState === 'error') throw new Error(get().saveError ?? 'Save failed')
      if (req.analysis !== 'transient') { // steady fields take well under a second: synchronous
        const run = await api.createSpatial(pid, req)
        const runs = await api.listRuns(pid)
        if (mine()) set({ spatial: run, runs })
        return
      }
      const started = await api.startSpatialJob(pid, req) // 404 / 409 / 422 arrive here, before any solving
      jobId = started.job_id
      if (get().project?.id !== pid) { abandonJob({ projectId: pid, jobId }); return }
      set({ spatialJob: { projectId: pid, jobId, status: started.status, progress: 0, workFraction: 0,
        round: null, roundsExpected: null, phase: 'Queued', elapsedS: 0, cancelling: false } })
      let failures = 0
      for (;;) {
        await sleep(POLL_MS)
        if (!mine()) return // project switched: abandonJob already cancelled it
        let job
        try {
          job = await api.getSpatialJob(pid, jobId)
          failures = 0
        } catch (e) {
          if (e instanceof ApiError && e.status === 404)
            throw new Error('The server no longer has this solve (it may have restarted). Solve again.')
          if (++failures >= 5) throw e
          continue
        }
        if (!mine()) return
        if (job.status === 'done' && job.run) {
          const runs = await api.listRuns(pid)
          if (mine()) set({ spatial: job.run, runs })
          return
        }
        if (job.status === 'failed') throw new Error(job.error ?? 'The field solve failed.')
        if (job.status === 'cancelled') { set({ spatialNotice: 'Solve cancelled. Nothing was stored.' }); return }
        const prev = get().spatialJob
        set({ spatialJob: { projectId: pid, jobId, status: job.status, progress: job.progress,
          workFraction: job.work_fraction ?? job.progress, round: job.round ?? null, roundsExpected: job.rounds_expected ?? null,
          phase: job.phase, elapsedS: job.elapsed_s, cancelling: job.cancel_requested || !!prev?.cancelling } })
      }
    } catch (e) {
      if (mine()) set({ spatialError: e instanceof Error ? e.message : String(e) })
    } finally {
      if (mine()) set({ spatialRunning: false, spatialJob: null })
    }
  },

  cancelSpatial: async () => {
    const job = get().spatialJob
    if (!job || job.cancelling) return
    set({ spatialJob: { ...job, cancelling: true, phase: 'Cancelling' } })
    try {
      await api.cancelSpatialJob(job.projectId, job.jobId) // the poll loop sees 'cancelled' and finishes
    } catch (e) {
      const cur = get().spatialJob
      if (cur?.jobId === job.jobId) set({ spatialJob: { ...cur, cancelling: false },
        spatialError: `Could not cancel: ${e instanceof Error ? e.message : String(e)}` })
    }
  },
  setFieldOverlay: (fieldOverlay) => set({ fieldOverlay }),

  loadRun: async (id) => {
    const { project } = get()
    if (!project) return
    const run = await api.getRun(project.id, id)
    if (run.type === 'steady') set({ steady: run as Run<SteadyResult> })
    else if (run.type === 'spatial') set({ spatial: run as Run<SpatialResult> })
    else set({ transient: run as Run<TransientResult> })
  },

  setCompare: async (id) => {
    const { project } = get()
    if (!project) return
    if (!id) { set({ compareId: null, compareRun: null }); return }
    set({ compareId: id })
    const run = await api.getRun(project.id, id)
    if (get().compareId === id) set({ compareRun: run as Run<SteadyResult> })
  },
}))

/** Results are stale when the saved document differs from the run's inputs, or edits are unsaved. */
export function useStale(kind: 'steady' | 'transient' | 'spatial' = 'steady'): boolean {
  return useWS((s) => {
    const run = kind === 'steady' ? s.steady : kind === 'transient' ? s.transient : s.spatial
    if (!run) return false
    if (kind === 'spatial') { // a field belongs to the steady or transient run it was solved from
      const base = (run.result as SpatialResult).analysis === 'transient' ? s.transient : s.steady
      if (base && run.base_run_id !== base.id) return true
    }
    return s.saveState !== 'saved' || s.serverHash !== run.input_hash
  })
}

/** The spatial field, when it is current and belongs to the displayed steady run (else null). */
export function useCurrentField(): SpatialResult | null {
  const spatial = useWS((s) => s.spatial)
  const stale = useStale('spatial')
  // the canvas shows steady fields only; a transient field has no single time to show
  return spatial && !stale && spatial.result.status === 'converged' && spatial.result.analysis !== 'transient' ? spatial.result : null
}

export function useMaterials(): Material[] {
  const library = useWS((s) => s.library)
  const custom = useWS((s) => s.project?.custom_materials)
  return custom?.length ? [...library, ...custom] : library
}

export function newId(prefix: string): string {
  return `${prefix}_${Math.random().toString(16).slice(2, 12)}`
}
