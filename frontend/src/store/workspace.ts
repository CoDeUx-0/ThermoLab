import { create } from 'zustand'
import { api, ApiError } from '../api/client'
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
  setFieldOverlay: (v: boolean) => void
  loadRun: (id: string) => Promise<void>
  setCompare: (id: string | null) => Promise<void>
  setShowResults: (v: boolean) => void
  setCanvasView: (v: CanvasView) => void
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
  fieldOverlay: true,
  compareId: null,
  compareRun: null,
  running: null,
  runError: null,
  showResults: true,
  canvasView: 'top',

  open: async (id) => {
    set({ project: null, loadError: null, past: [], future: [], runs: [], steady: null, transient: null, spatial: null, spatialError: null,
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

  close: () => set({ project: null }),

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
    set({ spatialRunning: true, spatialError: null })
    try {
      await get().save()
      if (get().saveState === 'error') throw new Error(get().saveError ?? 'Save failed')
      const run = await api.createSpatial(project.id, req)
      const runs = await api.listRuns(project.id)
      set({ spatial: run, runs })
    } catch (e) {
      set({ spatialError: e instanceof Error ? e.message : String(e) })
    } finally {
      set({ spatialRunning: false })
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
