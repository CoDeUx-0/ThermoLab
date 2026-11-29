import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api/client'
import { decodeFrame, fieldDataUrl, isolines, type Field } from '../lib/field'
import { niceTicks, thermalColor } from '../lib/thermal'
import { C0, U, degC, fmt, fmtDuration, fmtSig } from '../lib/units'
import { useStale, useWS, type SpatialJobState } from '../store/workspace'
import { transientCoupling, transientFootprints, transientStats, type CouplingMode, type TransientCoupling, type HeatInput, type LayerSpec, type SpatialModel, type SpatialResult, type SpatialSlice, type SpatialTarget } from '../types/results'
import { ChartFrame, LineChart, useWidth } from './charts'
import { TransientBlockView } from './TransientBlockView'
import { Button, Icon, IconButton, NumberField, Segmented, Select, Spinner, StatusChip, TextField, Toggle } from './ui'

const GRIDS = [
  { value: '50', label: 'Coarse', title: '50 cells on the long side' },
  { value: '100', label: 'Standard', title: '100 cells on the long side' },
  { value: '200', label: 'Fine', title: '200 cells on the long side' },
] as const
type GridKey = (typeof GRIDS)[number]['value']
const GRIDS_3D = [
  { value: '20000', label: '20k', title: 'Coarse: about 20,000 cells' },
  { value: '60000', label: '60k', title: 'Standard: about 60,000 cells' },
  { value: '150000', label: '150k', title: 'Fine: about 150,000 cells (a few seconds)' },
] as const
type Grid3Key = (typeof GRIDS_3D)[number]['value']
const GRIDS_T = [
  { value: '40', label: 'Coarse', title: '40 cells on the long side' },
  { value: '60', label: 'Standard', title: '60 cells on the long side' },
  { value: '100', label: 'Fine', title: '100 cells on the long side (slower: one solve per time step)' },
] as const
type GridTKey = (typeof GRIDS_T)[number]['value']
const STEPS_T = [
  { value: '150', label: '150', title: 'Base of 150 field time steps (up to twice as many with the finer steps after schedule changes)' },
  { value: '300', label: '300', title: 'Base of 300 field time steps (up to twice as many with the finer steps after schedule changes)' },
  { value: '600', label: '600', title: 'Base of 600 field time steps, slower (up to twice as many with the finer steps after schedule changes)' },
] as const
type StepsKey = (typeof STEPS_T)[number]['value']
/** Transient 3D block: one 3D solve per field step, so a smaller budget and at most 200 steps */
const GRIDS_3D_T = [
  { value: '20000', label: '20k', title: 'About 20,000 cells (default for transient 3D)' },
  { value: '60000', label: '60k', title: 'About 60,000 cells (slower: one 3D solve per time step)' },
] as const
type Grid3TKey = (typeof GRIDS_3D_T)[number]['value']
const STEPS_3D = [
  { value: '50', label: '50', title: 'Base of 50 field time steps (up to twice as many with the finer steps after schedule changes)' },
  { value: '100', label: '100', title: 'Base of 100 field time steps (up to twice as many with the finer steps after schedule changes)' },
  { value: '200', label: '200', title: 'Base of 200 field time steps, the 3D limit (up to twice as many with the finer steps after schedule changes)' },
] as const
type Steps3Key = (typeof STEPS_3D)[number]['value']
type Analysis = 'steady' | 'transient'

type LayerRow = LayerSpec & { key: number }
let layerKey = 0
/** Typical conductivities; the thickness comes from the package drawing and is always editable. */
const LAYER_PRESETS: { value: string; label: string; layer: LayerSpec }[] = [
  { value: 'cu', label: 'Copper tab / lead frame · k 390', layer: { name: 'Copper tab', thickness_m: 1e-3, k_w_mk: 390, rho_cp_j_m3k: 3.45e6 } },
  { value: 'attach', label: 'Solder die attach · k 50', layer: { name: 'Die attach', thickness_m: 5e-5, k_w_mk: 50 } },
  { value: 'die', label: 'Silicon die (heated) · k 148', layer: { name: 'Silicon die', thickness_m: 3e-4, k_w_mk: 148, heated: true, rho_cp_j_m3k: 1.63e6 } },
  { value: 'custom', label: 'Custom layer', layer: { name: 'Layer', thickness_m: 5e-4, k_w_mk: 1 } },
]
const AXIS_OF: Record<string, 'x' | 'y' | 'z'> = { left: 'x', right: 'x', front: 'y', back: 'y', bottom: 'z', top: 'z' }

const HEAT_INPUTS: { value: HeatInput; label: string }[] = [
  { value: 'volume', label: 'Throughout the body (volumetric)' },
  { value: 'top', label: 'Top face' }, { value: 'bottom', label: 'Bottom face' },
  { value: 'left', label: 'Left face (−x)' }, { value: 'right', label: 'Right face (+x)' },
  { value: 'front', label: 'Front face (−y)' }, { value: 'back', label: 'Back face (+y)' },
]
const SLICES: { value: SpatialSlice['id']; label: string; title: string }[] = [
  { value: 'top', label: 'Top', title: 'Top cell layer (seen from above)' },
  { value: 'mid', label: 'Mid', title: 'Mid-height cell layer' },
  { value: 'bottom', label: 'Bottom', title: 'Bottom cell layer (seen from above)' },
  { value: 'xz', label: 'x–z', title: 'Vertical section through the hot spot, along x' },
  { value: 'yz', label: 'y–z', title: 'Vertical section through the hot spot, along y' },
]
const FACE_NAME: Record<string, string> = { xmin: 'left', xmax: 'right', ymin: 'front', ymax: 'back', zmin: 'bottom', zmax: 'top' }

export function SpatialPanel() {
  const project = useWS((s) => s.project)!
  const steady = useWS((s) => s.steady)
  const spatial = useWS((s) => s.spatial)
  const runSpatial = useWS((s) => s.runSpatial)
  const busy = useWS((s) => s.spatialRunning)
  const error = useWS((s) => s.spatialError)
  const job = useWS((s) => s.spatialJob)
  const notice = useWS((s) => s.spatialNotice)
  const cancelSpatial = useWS((s) => s.cancelSpatial)
  const serverHash = useWS((s) => s.serverHash)
  const runSteady = useWS((s) => s.run)
  const runningSteady = useWS((s) => s.running)
  const fieldOverlay = useWS((s) => s.fieldOverlay)
  const setFieldOverlay = useWS((s) => s.setFieldOverlay)
  const transient = useWS((s) => s.transient)
  const steadyStale = useStale('steady')
  const transientStale = useStale('transient')
  const fieldStale = useStale('spatial')

  const [targets, setTargets] = useState<SpatialTarget[] | null>(null)
  const [targetsError, setTargetsError] = useState<string | null>(null)
  const [target, setTarget] = useState<string>(spatial?.request?.target ?? '')
  const [grid, setGrid] = useState<GridKey>((String(spatial?.request?.cells_long ?? 100) as GridKey))
  const [kOverride, setKOverride] = useState<number | null>(spatial?.request?.k_inplane_w_mk ?? null)
  const [coupling, setCoupling] = useState<CouplingMode>(spatial?.request?.coupling ?? 'one_way')
  const [modelPick, setModelPick] = useState<SpatialModel | null>(spatial?.request?.model === 'plate' || spatial?.request?.model === 'block' ? spatial.request.model : null)
  const [heatInput, setHeatInput] = useState<HeatInput | ''>(spatial?.request?.heat_input ?? '')
  const [grid3, setGrid3] = useState<Grid3Key>((String(spatial?.request?.max_cells ?? 60000) as Grid3Key))
  const [layers, setLayers] = useState<LayerRow[]>(() => (spatial?.request?.layers ?? []).map((l) => ({ ...l, key: ++layerKey })))
  const [areaFrac, setAreaFrac] = useState<number>(spatial?.request?.heat_area_fraction ?? 1)
  const [analysisPick, setAnalysis] = useState<Analysis>(spatial?.request?.analysis ?? 'steady')
  const [gridT, setGridT] = useState<GridTKey>(spatial?.request?.analysis === 'transient' && GRIDS_T.some((g) => g.value === String(spatial.request!.cells_long)) ? String(spatial.request!.cells_long) as GridTKey : '60')
  const [stepsT, setStepsT] = useState<StepsKey>(STEPS_T.some((g) => g.value === String(spatial?.request?.field_steps)) ? String(spatial!.request!.field_steps) as StepsKey : '300')
  const [grid3T, setGrid3T] = useState<Grid3TKey>(spatial?.request?.analysis === 'transient' && GRIDS_3D_T.some((g) => g.value === String(spatial.request!.max_cells)) ? String(spatial.request!.max_cells) as Grid3TKey : '20000')
  const [steps3, setSteps3] = useState<Steps3Key>(STEPS_3D.some((g) => g.value === String(spatial?.request?.field_steps)) ? String(spatial!.request!.field_steps) as Steps3Key : '200')

  useEffect(() => {
    let live = true
    api.spatialTargets(project.id).then((t) => { if (live) { setTargets(t); setTargetsError(null) } })
      .catch((e) => { if (live) setTargetsError(e instanceof Error ? e.message : String(e)) })
    return () => { live = false }
  }, [project.id, serverHash])

  useEffect(() => {
    if (!targets?.length) return
    if (!targets.some((t) => t.ref === target)) {
      setTarget((targets.find((t) => t.kind === 'component' && /pcb|board/i.test(t.name)) ?? targets[0]).ref)
    }
  }, [targets, target])

  const f = spatial?.result.status === 'converged' ? spatial.result : null
  const tgt0 = targets?.find((t) => t.ref === target)
  const tgt = tgt0 && { ...tgt0, model: tgt0.model ?? 'plate', models: tgt0.models ?? [tgt0.model ?? 'plate'] }
  const canTransient = tgt?.kind === 'component' || !!tgt?.models.includes('plate') // boards, plates, heat-sink bases, 3D blocks
  const analysis: Analysis = canTransient ? analysisPick : 'steady'
  const isT = analysis === 'transient'
  const steadyOk = steady?.result.status === 'converged'
  const transientOk = transient?.result.status === 'converged'
  const blockReason = isT
    ? (!transientOk ? 'Needs a converged transient run.' : transientStale ? 'The transient results are out of date with the current inputs.' : null)
    : (!steadyOk ? 'Needs a converged steady-state run.' : steadyStale ? 'The steady results are out of date with the current inputs.' : null)
  const materialK = useMemo(() => {
    if (!tgt0) return null
    const [kind, id] = tgt0.ref.split(':')
    const matId = kind === 'component' ? project.components.find((c) => c.id === id)?.material_id : project.heat_sinks.find((h) => h.id === id)?.material_id
    const lib = useWS.getState().library.concat(project.custom_materials ?? [])
    return lib.find((m) => m.id === matId) ?? null
  }, [tgt0, project])

  const model: SpatialModel = tgt && modelPick && tgt.models.includes(modelPick) ? modelPick : tgt?.model ?? 'plate'
  const comp = tgt?.kind === 'component' ? project.components.find((c) => `component:${c.id}` === tgt.ref) : undefined
  const needsHeatInput = model === 'block' && !!comp && comp.power_w > 0
  const heatInputRequired = needsHeatInput && comp?.junction_to_case_k_w != null
  const hi: HeatInput | null = !needsHeatInput ? null : heatInput || (heatInputRequired ? null : 'volume')
  const faceInput = hi !== null && hi !== 'volume'
  const stackDepth = faceInput && comp ? comp.size_m[AXIS_OF[hi]] : null
  const useLayers = faceInput ? layers : []
  const stackTotal = useLayers.reduce((a, l) => a + l.thickness_m, 0)
  const layerError = stackDepth !== null && stackTotal > stackDepth * (1 + 1e-9)
    ? `The layers add up to ${fmt(stackTotal * 1e3, 3)} mm, more than the part's ${fmt(stackDepth * 1e3, 3)} mm from the ${hi} face.` : null
  const missingInput = needsHeatInput && hi === null ? `Choose where the heat of ${comp!.name} enters its body.` : layerError
  const canCouple = tgt?.kind === 'component' && model === 'plate'
  const mode: CouplingMode = canCouple ? coupling : 'one_way'
  const pickTarget = (ref: string) => { setTarget(ref); setModelPick(null); setHeatInput(''); setLayers([]); setAreaFrac(1) }
  const controls = (
    <div className="space-y-2">
      <div className="grid grid-cols-1 gap-2 @lg:grid-cols-[minmax(0,1fr)_auto_auto] @lg:items-end">
        <Select label="Part" value={target} disabled={!targets?.length || busy}
          options={(targets ?? []).map((t) => ({ value: t.ref, label: `${t.name} · ${fmt(t.thickness_m * 1e3, 2)} mm${t.model === 'block' ? ' · 3D' : ''}`, group: t.kind === 'component' ? 'Components' : 'Heat-sink bases' }))} onChange={pickTarget} />
        <div className="min-w-0">
          <div className="mb-1 text-xs text-fg-muted">{model === 'block' ? 'Grid (cells)' : 'Grid'}</div>
          {model === 'block' && isT
            ? <Segmented ariaLabel="Grid size in cells" size="sm" value={grid3T} onChange={setGrid3T} options={GRIDS_3D_T.map((g) => ({ ...g }))} />
            : model === 'block'
            ? <Segmented ariaLabel="Grid size in cells" size="sm" value={grid3} onChange={setGrid3} options={GRIDS_3D.map((g) => ({ ...g }))} />
            : isT ? <Segmented ariaLabel="Grid resolution" size="sm" value={gridT} onChange={setGridT} options={GRIDS_T.map((g) => ({ ...g }))} />
            : <Segmented ariaLabel="Grid resolution" size="sm" value={grid} onChange={setGrid} options={GRIDS.map((g) => ({ ...g }))} />}
        </div>
        <div className="min-w-0">
          <div className="mb-1 text-xs text-fg-muted">Coupling</div>
          {canCouple ? (
            <Segmented ariaLabel="Coupling with the network model" size="sm" value={coupling} onChange={setCoupling}
              options={[{ value: 'one_way', label: 'One-way', title: 'Field only; the network results are not changed' },
                { value: 'two_way', label: 'Two-way', title: isT ? 'Feed the resolved spreading back into the transient network and iterate (several transient solves)' : 'Feed the resolved spreading back into the network and iterate' }]} />
          ) : <div className="flex h-7 items-center text-xs text-fg-subtle" title={model === 'block' ? 'Two-way coupling is available for the 2D plate model' : 'A heat-sink base already carries a spreading resistance in the network'}>One-way only</div>}
        </div>
      </div>
      {tgt && (tgt.models.length > 1 || model === 'block' || canTransient) && (
        <div className="flex flex-wrap items-end gap-x-4 gap-y-2">
          {canTransient && (
            <div className="min-w-0">
              <div className="mb-1 text-xs text-fg-muted">Analysis</div>
              <Segmented ariaLabel="Steady or transient field" size="sm" value={analysis} onChange={setAnalysis}
                options={[{ value: 'steady', label: 'Steady', title: 'Field of the current steady run' },
                  { value: 'transient', label: 'Transient', title: 'Field over time, stepped with the current transient run' }]} />
            </div>
          )}
          {isT && (
            <div className="min-w-0">
              <div className="mb-1 text-xs text-fg-muted">Time steps (max)</div>
              {model === 'block'
                ? <Segmented ariaLabel="Most field time steps" size="sm" value={steps3} onChange={setSteps3} options={STEPS_3D.map((g) => ({ ...g }))} />
                : <Segmented ariaLabel="Most field time steps" size="sm" value={stepsT} onChange={setStepsT} options={STEPS_T.map((g) => ({ ...g }))} />}
            </div>
          )}
          <div className="min-w-0">
            <div className="mb-1 text-xs text-fg-muted">Model</div>
            {tgt.models.length > 1 ? (
              <Segmented ariaLabel="Conduction model" size="sm" value={model} onChange={setModelPick}
                options={[{ value: 'plate', label: '2D plate', title: 'In-plane conduction, uniform through the thickness' },
                  { value: 'block', label: '3D block', title: 'Full 3D conduction, including through the thickness' }]} />
            ) : <div className="flex h-7 items-center text-xs text-fg-subtle" title={model === 'block' ? 'Thickness is more than 25 % of the smaller in-plane side: a 2D plate does not apply' : 'Thin part: in-plane conduction'}>{model === 'block' ? '3D block' : '2D plate'}</div>}
          </div>
          {needsHeatInput && (
            <Select label={heatInputRequired ? 'Heat enters through (required)' : 'Heat enters through'} value={hi ?? ''} disabled={busy}
              options={[...(hi === null ? [{ value: '' as const, label: 'Choose…' }] : []), ...HEAT_INPUTS]} onChange={(v) => setHeatInput(v)} />
          )}
        </div>
      )}
      {model === 'block' && faceInput && (
        <LayerStack face={hi!} layers={layers} onChange={setLayers} depth={stackDepth!} total={stackTotal} error={layerError}
          areaFrac={areaFrac} onAreaFrac={setAreaFrac} disabled={busy} showCapacity={isT} />
      )}
      <div className="grid grid-cols-1 gap-2 @lg:grid-cols-[minmax(0,1fr)_auto] @lg:items-end">
        <NumberField label={model === 'block' ? (useLayers.length ? 'Body k (beyond the layers)' : 'Conductivity k') : 'In-plane k'} unit={U.kWmK} value={kOverride} allowEmpty min={0} minExclusive digits={4}
          placeholder={materialK ? `material ${fmtSig(materialK.conductivity_w_mk, 3)}` : 'material value'}
          onCommit={setKOverride} disabled={busy} />
        <Button variant="primary" icon={<Icon.Play size={12} />} loading={busy} disabled={!!blockReason || !!missingInput || !target || busy}
          title={blockReason ?? missingInput ?? (isT ? (mode === 'two_way' ? 'Solve the 2D field over the transient run and iterate the coupling (a few field runs; tens of seconds)' : `Solve the ${model === 'block' ? '3D' : '2D'} field over the transient run (one solve per time step; ${model === 'block' ? 'up to a minute' : 'several seconds'})`) : `Solve the ${model === 'block' ? '3D' : '2D'} temperature field of the selected part`)}
          onClick={() => runSpatial(isT && model === 'block'
            ? { target, cells_long: 400, max_cells: Number(grid3T), k_inplane_w_mk: kOverride, coupling: 'one_way', model, heat_input: hi,
                layers: useLayers.map(({ key: _k, ...l }) => l), heat_area_fraction: faceInput ? areaFrac : 1, analysis: 'transient', field_steps: Number(steps3) }
            : isT
            ? { target, cells_long: Number(gridT), k_inplane_w_mk: kOverride, coupling: mode, model: 'plate', analysis: 'transient', field_steps: Number(stepsT) }
            : model === 'block'
            ? { target, cells_long: 400, max_cells: Number(grid3), k_inplane_w_mk: kOverride, coupling: 'one_way', model, heat_input: hi,
                layers: useLayers.map(({ key: _k, ...l }) => l), heat_area_fraction: faceInput ? areaFrac : 1 }
            : { target, cells_long: Number(grid), k_inplane_w_mk: kOverride, coupling: mode, model })}>
          {isT ? (mode === 'two_way' ? 'Solve coupled over time' : 'Solve over time') : mode === 'two_way' ? 'Solve coupled' : 'Solve field'}
        </Button>
      </div>
    </div>
  )

  return (
    <ChartFrame title="Spatial field · finite volume"
      subtitle="Temperature inside one part (2D plate or 3D block), driven by the current steady or transient run (sub-model)"
      table={f?.analysis === 'transient' ? { headers: ['Footprint', 'Coupling', 'Peak max (°C)', 'Peak at (s)', 'Peak mean (°C)', 'Final mean (°C)'],
        rows: transientFootprints(f).map((p) => [p.name, p.coupling === 'heat_flow' ? 'imposed heat flow' : 'lumped temperature', degC(p.peak_max_k, 2), fmt(p.peak_time_s, 0), degC(p.peak_mean_k, 2), degC(p.final_mean_k, 2)]) }
      : f ? { headers: ['Footprint', f.model === 'block' ? 'Face' : 'Coupling', 'Heat in (W)', 'Mean (°C)', 'Max (°C)', 'Rise vs part mean (K)', 'Spreading R (K/W)', 'Lumped spreading R (K/W)'],
        rows: f.footprints.map((p) => [p.name, f.model === 'block' ? (p.faces ?? []).map((x) => FACE_NAME[x.face]).join(', ') : p.coupling === 'heat_flow' ? 'imposed heat flow' : 'lumped temperature', fmt(p.heat_in_w, 3), degC(p.mean_temperature_k, 2), degC(p.max_temperature_k, 2),
          fmt(p.rise_above_plate_mean_k, 2), fmtSig(p.spreading_resistance_k_w, 3), fmtSig(p.lumped_spreading_k_w, 3)]) } : undefined}>
      <div className="@container space-y-3">
        {controls}
        {kOverride === null && tgt?.kind === 'component' && model === 'plate' && (
          <p className="text-[11px] leading-snug text-fg-subtle">Boards: in-plane k is set by copper (roughly 15–60 W/m·K for multilayer boards with planes); leave empty to use the material value.</p>
        )}
        {mode === 'two_way' && (
          <p className="text-[11px] leading-snug text-fg-subtle">{isT
            ? 'Two-way adds each heat-feeding part\u2019s effective spreading resistance (the best fit of its footprint rise over the run) to its connection and re-runs the transient network and field until the resistances settle within 1 % (typically 2–4 rounds). The stored transient run is not changed.'
            : 'Two-way adds the resolved spreading resistance under each heat-feeding part to its connection and re-solves the network until the heat flows settle (typically 3–5 rounds). The stored steady run is not changed.'}</p>
        )}
        {targetsError && <p className="text-xs text-danger" role="alert">{targetsError}</p>}
        {needsHeatInput && (
          <p className="text-[11px] leading-snug text-fg-subtle">{heatInputRequired
            ? 'This part has a junction-to-case resistance: its heat reaches the body at the case reference surface (exposed pad, tab or lid). Pick that face, or volumetric for a part that heats throughout.'
            : 'Volumetric spreads the power uniformly through the body; pick a face if the heat enters there.'}</p>
        )}
        {targets && !targets.length && <p className="text-xs text-fg-muted">No part to model in this design. Add a component or a heat sink.</p>}
        {blockReason && (
          <div className="flex flex-wrap items-center gap-2 rounded-xs border border-line bg-panel-2 px-2.5 py-1.5 text-xs text-warn">
            <Icon.Warn size={12} /><span className="min-w-0 flex-1">{blockReason} The field takes its boundary conditions from it.</span>
            {isT
              ? <Button icon={<Icon.Play size={11} />} loading={runningSteady === 'transient'} disabled={!!runningSteady} onClick={() => runSteady('transient')}>Run transient</Button>
              : <Button icon={<Icon.Play size={11} />} loading={runningSteady === 'steady'} disabled={!!runningSteady} onClick={() => runSteady('steady')}>Run steady</Button>}
          </div>
        )}
        {error && <p className="rounded-xs border border-danger/40 px-2.5 py-1.5 text-xs text-danger" role="alert">{error}</p>}
        {notice && !busy && <p className="text-xs text-fg-muted" role="status">{notice}</p>}
        {job && <SolveProgress job={job} onCancel={cancelSpatial} />}
        {busy && !job && !f && <div className="flex h-40 items-center justify-center gap-2 text-xs text-fg-muted"><Spinner />{isT ? `Preparing the transient ${model === 'block' ? '3D ' : ''}field…` : 'Solving the field…'}</div>}
        {!f && !busy && !error && !blockReason && (
          <p className="text-xs text-fg-muted">{isT
            ? (model === 'block'
              ? 'Solves the 3D field of the part over time, stepping with the transient run (at most 200 steps): at every step it takes that step\'s heat flows, temperatures, surface coefficients and power. Shows when and where the part peaks inside, and how a heated die layer compares with the lumped junction.'
              : 'Solves the 2D field of the part over time, stepping with the transient run: at every step it takes that step\'s heat flows, temperatures, surface coefficients and power. Shows when and where the plate peaks, and how far it departs from the lumped curve.')
            : 'Solves steady conduction inside the part on a finite-volume grid (2D for thin plates, 3D for thick parts), using the heat flows, temperatures and surface coefficients of the current steady run as boundary conditions. Shows hot spots, gradients and the spreading resistance the lumped model leaves out.'}</p>
        )}
        {f && (
          <div className={busy ? 'pointer-events-none opacity-60 transition-opacity' : ''} aria-busy={busy}>
            {fieldStale && (
              <div className="mb-2 flex items-center gap-1.5 text-xs text-warn"><Icon.Warn size={12} />Field is from an earlier {f.analysis === 'transient' ? 'transient' : 'steady'} run or inputs: solve again to update.{f.analysis === 'transient' ? '' : ' It is hidden on the canvas.'}</div>
            )}
            <div className="mb-2 flex flex-wrap items-baseline gap-x-3 gap-y-0.5 text-xs">
              <span className="font-medium text-fg">{f.name}</span>
              <span className="tabular-nums text-fg-muted">{f.analysis === 'transient' ? 'transient · ' : ''}{f.model === 'block' ? '3D · ' : ''}{(f.cells_3d ?? f.cells).join(' × ')} cells · {fmt(f.size_m[0] * 1e3, 1)} × {fmt(f.size_m[1] * 1e3, 1)} × {fmt(f.thickness_m * 1e3, 2)} mm</span>
              <GridBadge f={f} />
              {f.analysis === 'transient' && <TimeBadge f={f} />}
              {f.analysis !== 'transient' && f.target.startsWith('component:') && f.plane_axes.join('') === 'xy' && (
                <span className="ml-auto"><Toggle label="Show on canvas" checked={fieldOverlay} onChange={setFieldOverlay} disabled={fieldStale} /></span>
              )}
            </div>
            {f.analysis === 'transient' ? (f.model === 'block' && f.slices ? <TransientBlockView f={f} /> : <>
              <TransientView f={f} />
              {transientCoupling(f) && <CoupledPeaks f={f} c={transientCoupling(f)!} />}
            </>) : <>
              {f.model === 'block' && f.slices ? <BlockViews f={f} /> : <FieldMap f={f} />}
              {f.coupling?.mode === 'two_way' && <CoupledTemps f={f} />}
              <FieldStats f={f} />
            </>}
            {(f.warnings.length > 0 || f.notes.length > 0) && (
              <ul className="mt-3 space-y-1.5 text-xs">
                {f.warnings.map((w) => <li key={w} className="flex gap-1.5 text-warn"><span className="mt-0.5 shrink-0"><Icon.Warn size={12} /></span><span>{w}</span></li>)}
                {f.notes.map((n) => <li key={n} className="flex gap-1.5 text-fg-muted"><span className="mt-0.5 shrink-0 text-info"><Icon.Info size={12} /></span><span>{n}</span></li>)}
              </ul>
            )}
            <details className="mt-3 text-xs">
              <summary className="cursor-pointer select-none rounded-xs text-fg-muted hover:text-fg">Method and sub-model assumptions</summary>
              <p className="mt-1.5 text-fg-muted">{f.method}.</p>
              <ul className="mt-1 list-disc space-y-1 pl-4 text-fg-muted">{f.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
            </details>
          </div>
        )}
      </div>
    </ChartFrame>
  )
}

/** Shown before an estimate of the time left: the first steps (start-up, first factorisations, the field steps
 * clustered after t = 0) say little about the rest. */
const ETA_MIN_FRACTION = 0.05
const ETA_MIN_ELAPSED_S = 2

/** Time left from the engine's share of the work done (lumped and field steps weighted by their measured cost; two-way
 * coupling: rounds done of rounds expected), or null while that share is too small to extrapolate. */
function timeLeftS(workFraction: number, elapsedS: number): number | null {
  if (!(workFraction >= ETA_MIN_FRACTION) || !(elapsedS >= ETA_MIN_ELAPSED_S) || workFraction > 1) return null
  return elapsedS * (1 - workFraction) / workFraction
}

/** Live state of a background transient-field solve: bar and percentage of the work done, elapsed, the coupling round
 * (two-way), an estimate of the time left, and Cancel. */
function SolveProgress({ job, onCancel }: { job: SpatialJobState; onCancel: () => void }) {
  const pct = Math.min(100, Math.floor(job.progress * 100))
  const left = job.cancelling || job.status !== 'running' ? null : timeLeftS(job.workFraction, job.elapsedS)
  const rounds = job.round !== null && job.roundsExpected !== null
    ? `round ${job.round} of ${job.round >= job.roundsExpected ? job.roundsExpected : `~${job.roundsExpected}`}` : null
  const label = job.cancelling ? 'Cancelling: stopping at the next time step…'
    : job.status === 'queued' ? 'Waiting for a free solver…' : `${job.phase}…`
  return (
    <div className="rounded-xs border border-line bg-panel-2 px-2.5 py-2">
      <div className="flex items-center gap-2 text-xs">
        <span className="min-w-0 flex-1 truncate text-fg" aria-live="polite">{label}</span>
        <span className="tabular-nums text-fg-muted" aria-hidden>{pct}%</span>
        <Button size="sm" variant="ghost" icon={<Icon.Close size={11} />} aria-disabled={job.cancelling || undefined}
          className={job.cancelling ? 'opacity-40' : ''} title="Stop the solve; nothing is stored"
          onClick={() => { if (!job.cancelling) onCancel() }}>{job.cancelling ? 'Cancelling' : 'Cancel'}</Button>
      </div>
      <div role="progressbar" aria-label="Transient field solve, share of the work done" aria-valuemin={0} aria-valuemax={100}
        aria-valuenow={pct} aria-valuetext={`${pct}% done${rounds ? `, ${rounds}` : ''}`} className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-raised">
        <div className={`h-full rounded-full transition-[width] duration-300 ${job.cancelling ? 'bg-fg-subtle' : 'bg-accent'}`} style={{ width: `${pct}%` }} />
      </div>
      <div className="mt-1 flex justify-between gap-2 text-[11px] tabular-nums text-fg-subtle">
        <span>Elapsed {fmtDuration(job.elapsedS)}{rounds ? ` · ${rounds}` : ''}</span>
        <span>{job.cancelling ? 'Nothing will be stored' : left === null ? (job.status === 'queued' ? '' : 'Estimating time left…') : `About ${fmtDuration(Math.max(1, left))} left`}</span>
      </div>
    </div>
  )
}

function CoupledTemps({ f }: { f: SpatialResult }) {
  const c = f.coupling!
  const select = useWS((s) => s.select)
  const comps = (c.components ?? []).filter((x) => Math.abs(x.delta_k) >= 0.05)
  return (
    <section className="mt-3 rounded-xs border border-line bg-panel-2 p-2.5" aria-label="Corrected temperatures from two-way coupling">
      <div className="mb-1.5 flex flex-wrap items-baseline gap-x-2 text-xs">
        <span className="font-medium text-fg">Corrected temperatures</span>
        <span className={c.converged ? 'text-fg-muted' : 'text-warn'}>{c.converged ? `two-way coupling converged in ${c.iterations} rounds` : `did not converge in ${c.iterations} rounds`}</span>
        <span className="text-fg-subtle">network re-solved with the resolved spreading; the steady run above is unchanged</span>
      </div>
      <table className="w-full text-xs tabular-nums">
        <thead className="text-fg-muted"><tr>{['Component', 'Network', 'Coupled', 'Δ', 'Status'].map((h, i) => <th key={h} className={`border-b border-line px-2 py-1 font-medium ${i ? 'whitespace-nowrap text-right' : 'text-left'}`}>{h}</th>)}</tr></thead>
        <tbody>
          {comps.map((x) => (
            <tr key={x.id} className="hover:bg-panel">
              <td className="border-b border-line px-2 py-1"><button className="rounded-xs text-left text-fg hover:underline" onClick={() => select({ type: 'component', id: x.id })}>{x.name}</button><span className="ml-1 text-fg-subtle">{x.basis}</span></td>
              <td className="border-b border-line px-2 py-1 text-right">{degC(x.lumped_k)} °C</td>
              <td className="border-b border-line px-2 py-1 text-right font-medium text-fg">{degC(x.coupled_k)} °C</td>
              <td className={`whitespace-nowrap border-b border-line px-2 py-1 text-right ${x.delta_k > 0.05 ? 'text-danger' : x.delta_k < -0.05 ? 'text-ok' : 'text-fg-muted'}`}>{x.delta_k > 0 ? '+' : ''}{fmt(x.delta_k, 1)} K</td>
              <td className="border-b border-line px-2 py-1 text-right"><span className="inline-flex justify-end"><StatusChip status={x.status} /></span></td>
            </tr>
          ))}
          {!comps.length && <tr><td colSpan={5} className="px-2 py-1 text-fg-muted">No component changes by more than 0.05 K.</td></tr>}
        </tbody>
      </table>
      {(c.edges ?? []).length > 0 && (
        <p className="mt-1.5 text-[11px] text-fg-muted">
          {(c.edges ?? []).map((e) => `${e.label}: +${fmtSig(e.added_resistance_k_w, 3)} K/W, ${fmt(e.lumped_heat_w, 2)} → ${fmt(e.coupled_heat_w, 2)} W`).join(' · ')}
        </p>
      )}
    </section>
  )
}

function CoupledPeaks({ f, c }: { f: SpatialResult; c: TransientCoupling }) {
  const select = useWS((s) => s.select)
  const tu = timeUnit(f.time?.duration_s ?? 1)
  const tfmt = (t: number) => `${fmt(t / tu.k, tu.digits)} ${tu.unit}`
  const comps = c.components.filter((x) => Math.abs(x.delta_k) >= 0.05)
  return (
    <section className="mt-3 rounded-xs border border-line bg-panel-2 p-2.5" aria-label="Corrected peak temperatures from two-way coupling">
      <div className="mb-1.5 flex flex-wrap items-baseline gap-x-2 text-xs">
        <span className="font-medium text-fg">Corrected peaks</span>
        <span className={c.converged ? 'text-fg-muted' : 'text-warn'}>{c.converged ? `two-way coupling converged in ${c.iterations} rounds` : `did not converge in ${c.iterations} rounds`}</span>
        <span className="text-fg-subtle">transient network re-run with the resolved spreading; the stored transient run is unchanged</span>
      </div>
      <table className="w-full text-xs tabular-nums">
        <thead className="text-fg-muted"><tr>{['Component', 'Network peak', 'Coupled peak', 'Δ', 'at time', 'Status'].map((h, i) => <th key={h} className={`border-b border-line px-2 py-1 font-medium ${i ? 'whitespace-nowrap text-right' : 'text-left'}`}>{h}</th>)}</tr></thead>
        <tbody>
          {comps.map((x) => (
            <tr key={x.id} className="hover:bg-panel">
              <td className="border-b border-line px-2 py-1"><button className="rounded-xs text-left text-fg hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent" onClick={() => select({ type: 'component', id: x.id })}>{x.name}</button><span className="ml-1 text-fg-subtle">{x.basis}</span></td>
              <td className="whitespace-nowrap border-b border-line px-2 py-1 text-right" title={`at ${tfmt(x.network_peak_time_s)}`}>{degC(x.network_peak_k)} °C</td>
              <td className="whitespace-nowrap border-b border-line px-2 py-1 text-right font-medium text-fg">{degC(x.coupled_peak_k)} °C</td>
              <td className={`whitespace-nowrap border-b border-line px-2 py-1 text-right ${x.delta_k > 0.05 ? 'text-danger' : x.delta_k < -0.05 ? 'text-ok' : 'text-fg-muted'}`}>{x.delta_k > 0 ? '+' : ''}{fmt(x.delta_k, 1)} K</td>
              <td className="whitespace-nowrap border-b border-line px-2 py-1 text-right">{tfmt(x.coupled_peak_time_s)}</td>
              <td className="border-b border-line px-2 py-1 text-right"><span className="inline-flex justify-end"><StatusChip status={x.status} /></span></td>
            </tr>
          ))}
          {!comps.length && <tr><td colSpan={6} className="px-2 py-1 text-fg-muted">No component peak changes by more than 0.05 K.</td></tr>}
        </tbody>
      </table>
      {c.edges.length > 0 && (
        <p className="mt-1.5 text-[11px] text-fg-muted">
          {c.edges.map((e) => `${e.label}: +${fmtSig(e.added_resistance_k_w, 3)} K/W` + (e.one_way_peak_heat_w != null && e.coupled_peak_heat_w != null ? `, peak heat ${fmt(e.one_way_peak_heat_w, 2)} → ${fmt(e.coupled_peak_heat_w, 2)} W` : '')).join(' · ')}
        </p>
      )}
    </section>
  )
}

export function TimeBadge({ f }: { f: SpatialResult }) {
  const e = f.time_convergence?.estimated_error_k
  if (e == null) return null
  const ok = e <= 0.5
  return (
    <span className={`inline-flex items-center gap-1 rounded-xs border px-1.5 py-px text-[11px] tabular-nums ${ok ? 'border-ok/40 text-ok' : 'border-warn/40 text-warn'}`}
      title={`Difference from the same field with each pair of time steps merged into one (steps up to ${fmt(f.time_convergence!.compared_step_s, 0)} s), compared at common times (backward Euler is first order: the difference estimates the error)`}>
      {ok ? <Icon.Check size={10} /> : <Icon.Warn size={10} />}time-step error ≈ {fmtSig(e, 2)} K
    </span>
  )
}

/** Field time steps: "N × h s", or "N, h_min–h_max s (adaptive)" when they vary around schedule events. */
export function stepsText(t: NonNullable<SpatialResult['time']>): string {
  const d = (v: number) => fmt(v, v < 1 ? 2 : 0)
  const lumped = t.field_step_s > t.lumped_step_s ? ` (lumped ${d(t.lumped_step_s)} s)` : ''
  const lo = t.field_step_min_s ?? t.field_step_s, hi = t.field_step_max_s ?? t.field_step_s
  if (t.adaptive && hi > lo) return `${t.field_steps}, ${d(lo)}–${d(hi)} s, finer after schedule changes${lumped}`
  return `${t.field_steps} × ${d(t.field_step_s)} s${lumped}`
}

/** Time unit for a run: seconds up to 10 min, then minutes, then hours. */
export function timeUnit(duration: number): { unit: string; k: number; digits: number } {
  if (duration <= 600) return { unit: 's', k: 1, digits: 0 }
  if (duration <= 7200) return { unit: 'min', k: 60, digits: 1 }
  return { unit: 'h', k: 3600, digits: 2 }
}

/** Stored frames as plain fields (decodes the compact u16-base64 encoding). */
function useFrames(f: SpatialResult): { time_s: number; temperature_k: Field }[] {
  return useMemo(() => (f.frames ?? []).map((fr) => fr.q !== undefined && fr.lo_k !== undefined && fr.scale_k !== undefined
    ? { time_s: fr.time_s, temperature_k: decodeFrame({ time_s: fr.time_s, lo_k: fr.lo_k, scale_k: fr.scale_k, q: fr.q }, f.cells[0], f.cells[1]) }
    : { time_s: fr.time_s, temperature_k: fr.temperature_k ?? [] }), [f.frames, f.cells])
}

function TransientView({ f }: { f: SpatialResult }) {
  const frames = useFrames(f)
  const s = transientStats(f)
  const tu = timeUnit(f.time?.duration_s ?? frames[frames.length - 1]?.time_s ?? 1)
  const tfmt = (t: number) => `${fmt(t / tu.k, tu.digits)} ${tu.unit}`
  const peakIdx = Math.max(0, frames.findIndex((x) => x.time_s === s.peak_time_s))
  const [idx, setIdx] = useState(peakIdx)
  const [playing, setPlaying] = useState(false)
  useEffect(() => { setIdx(peakIdx); setPlaying(false) }, [f, peakIdx])
  useEffect(() => {
    if (!playing) return
    const id = window.setInterval(() => setIdx((i) => {
      if (i >= frames.length - 1) { setPlaying(false); return i }
      return i + 1
    }), 160)
    return () => window.clearInterval(id)
  }, [playing, frames.length])
  const fr = frames[Math.min(idx, frames.length - 1)]
  // one colour range for every frame, so frames compare
  const lo = Math.min(...(f.series?.min_k ?? [s.min_k])), hi = Math.max(...(f.series?.max_k ?? [s.max_k]))
  const view = useMemo<SpatialResult | null>(() => {
    if (!fr) return null
    let best = -Infinity, bi = 0, bj = 0
    ;(fr.temperature_k ?? []).forEach((row, j) => row.forEach((v, i) => { if (v !== null && v > best) { best = v; bi = i; bj = j } }))
    return { ...f, temperature_k: fr.temperature_k ?? [],
      stats: { ...f.stats, min_k: lo, max_k: hi, hotspot_m: [f.origin_m[0] + f.x_m[bi], f.origin_m[1] + f.y_m[bj]] } }
  }, [f, fr, lo, hi])
  if (!fr || !view) return <p className="text-xs text-fg-muted">No frames in this result.</p>
  const times = f.times_s ?? []
  const nearest = (t: number) => frames.reduce((b, x, k) => (Math.abs(x.time_s - t) < Math.abs(frames[b].time_s - t) ? k : b), 0)
  const frMax = Math.max(...(fr.temperature_k ?? []).flat().filter((v): v is number => v !== null))
  const items: [string, string][] = [
    ['Peak max', `${degC(s.max_k)} °C at ${tfmt(s.peak_time_s)}`],
    ['Lumped at peak', `${degC(s.lumped_temperature_k)} °C (plate mean ${s.mean_k - s.lumped_temperature_k >= 0 ? '+' : ''}${fmt(s.mean_k - s.lumped_temperature_k, 2)} K)`],
    ['Final max / mean', `${degC(s.final_max_k)} / ${degC(s.final_mean_k)} °C`],
    ['Largest mean − lumped', `${s.max_mean_minus_lumped_k >= 0 ? '+' : ''}${fmt(s.max_mean_minus_lumped_k, 2)} K at ${tfmt(s.max_deviation_time_s)}`],
    ['Time steps', stepsText(f.time!)],
    ['Energy balance', `${s.energy_balance_error.toExponential(1)} rel. (worst step)`],
  ]
  return (
    <div>
      <div className="mb-1.5 flex flex-wrap items-center gap-2">
        <Button size="sm" icon={playing ? <Icon.Pause size={11} /> : <Icon.Play size={11} />}
          onClick={() => { if (!playing && idx >= frames.length - 1) setIdx(0); setPlaying(!playing) }}
          title={playing ? 'Pause' : 'Play the field over time'}>{playing ? 'Pause' : 'Play'}</Button>
        <input type="range" min={0} max={frames.length - 1} step={1} value={idx} aria-label="Time"
          aria-valuetext={`t = ${tfmt(fr.time_s)}, plate max ${degC(frMax)} °C`}
          onChange={(e) => { setPlaying(false); setIdx(Number(e.target.value)) }}
          className="h-1.5 min-w-[120px] flex-1 cursor-pointer accent-[var(--color-accent)]" />
        <span className="w-[150px] text-right text-[11px] tabular-nums text-fg"><b className="font-medium">t = {tfmt(fr.time_s)}</b><span className="text-fg-muted"> · max {degC(frMax)} °C</span></span>
        <Button size="sm" variant="ghost" onClick={() => { setPlaying(false); setIdx(peakIdx) }} disabled={idx === peakIdx} title="Show the time of the peak temperature">Peak</Button>
      </div>
      <FieldMap f={view} />
      <p className="mt-0.5 text-[11px] text-fg-subtle">{frames.length} stored frames · one colour range for all times ({degC(lo)}–{degC(hi)} °C) · the ring marks the hottest cell at this time.</p>
      <div className="mt-3">
        <LineChart x={times.map((t) => t / tu.k)} xLabel="Time" xUnit={tu.unit} yLabel="Temperature" yUnit="°C" height={200}
          xFormat={(v) => fmt(v, Number.isInteger(Math.round(v * 1e6) / 1e6) ? 0 : 1)} cursorX={fr.time_s / tu.k} onPick={(i) => { setPlaying(false); setIdx(nearest(times[i])) }}
          series={[
            { label: 'Plate max', values: (f.series?.max_k ?? []).map((v) => v - C0), color: 'var(--color-danger)' },
            { label: 'Plate mean', values: (f.series?.mean_k ?? []).map((v) => v - C0), color: 'var(--color-accent)' },
            { label: 'Lumped node', values: (f.series?.lumped_k ?? []).map((v) => v - C0), color: 'var(--color-fg)', dashed: true, z: 1, halo: true },
          ]} />
        <p className="mt-0.5 text-[11px] text-fg-subtle">Click the chart to show that time on the map.</p>
      </div>
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1 text-xs @xl:grid-cols-3">
        {items.map(([k, v]) => <div key={k} className="min-w-0"><dt className="text-fg-muted">{k}</dt><dd className="tabular-nums text-fg [overflow-wrap:anywhere]">{v}</dd></div>)}
      </dl>
      {f.footprints.length > 0 && (
        <table className="mt-3 w-full text-xs tabular-nums">
          <thead className="text-fg-muted"><tr>{['Footprint', 'Peak max', 'at', 'Peak mean', 'At this time'].map((h, i) => <th key={h} className={`border-b border-line px-2 py-1 font-medium ${i ? 'whitespace-nowrap text-right' : 'text-left'}`}>{h}</th>)}</tr></thead>
          <tbody>
            {transientFootprints(f).map((p) => {
              const k = times.findIndex((t) => t === fr.time_s)
              return (
                <tr key={p.ref}>
                  <td className="border-b border-line px-2 py-1 text-fg">{p.name}<span className="ml-1 text-fg-subtle" title={p.coupling === 'heat_flow' ? 'Lumped heat flow imposed over the footprint' : 'Held at the lumped temperature of this part'}>{p.coupling === 'heat_flow' ? 'flux' : 'temp.'}</span></td>
                  <td className="border-b border-line px-2 py-1 text-right">{degC(p.peak_max_k)} °C</td>
                  <td className="border-b border-line px-2 py-1 text-right">{tfmt(p.peak_time_s)}</td>
                  <td className="border-b border-line px-2 py-1 text-right">{degC(p.peak_mean_k)} °C</td>
                  <td className="border-b border-line px-2 py-1 text-right">{k >= 0 ? `${degC(p.mean_k[k])} °C mean` : '—'}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
    </div>
  )
}

function GridBadge({ f }: { f: SpatialResult }) {
  const e = f.grid_convergence.estimated_error_k
  if (e === null) return null
  const ok = e <= 0.5
  return (
    <span className={`inline-flex items-center gap-1 rounded-xs border px-1.5 py-px text-[11px] tabular-nums ${ok ? 'border-ok/40 text-ok' : 'border-warn/40 text-warn'}`}
      title={`Richardson estimate from a ${f.grid_convergence.coarse_cells?.join(' × ')} grid (second order: error ≈ difference / 3)`}>
      {ok ? <Icon.Check size={10} /> : <Icon.Warn size={10} />}grid error ≈ {fmtSig(e, 2)} K
    </span>
  )
}

function FieldStats({ f }: { f: SpatialResult }) {
  const s = f.stats
  const items: [string, string][] = [
    ['Min / mean / max', `${degC(s.min_k)} / ${degC(s.mean_k)} / ${degC(s.max_k)} °C`],
    ['Lumped node', `${degC(s.lumped_temperature_k)} °C (mean ${s.mean_minus_lumped_k >= 0 ? '+' : ''}${fmt(s.mean_minus_lumped_k, 2)} K)`],
    ['Hot spot', s.hotspot_3d_m ? `x ${fmt(s.hotspot_3d_m[0] * 1e3, 1)}, y ${fmt(s.hotspot_3d_m[1] * 1e3, 1)}, z ${fmt(s.hotspot_3d_m[2] * 1e3, 1)} mm`
      : `${f.plane_axes[0]} ${fmt(s.hotspot_m[0] * 1e3, 1)}, ${f.plane_axes[1]} ${fmt(s.hotspot_m[1] * 1e3, 1)} mm`],
    ['Energy balance', `${s.energy_balance_error.toExponential(1)} rel.`],
  ]
  if (f.model === 'block') {
    if (s.through_thickness_max_k !== undefined) items.push([`Across thinnest side (${s.thinnest_axis})`, `up to ${fmt(s.through_thickness_max_k, 2)} K`])
    const frac = f.heat_area_fraction ?? 1
    items.push(['Heat input', (f.heat_input == null ? 'none (no power)' : f.heated_layer ? `heated layer (${f.heated_layer.name})` : f.heat_input === 'volume' ? 'volumetric' : `${f.heat_input} face`)
      + (frac < 1 ? `, ${fmt(frac * 100, 0)} % patch` : '')])
    if (f.layers?.length) items.push(['Layers', `${f.layers.length} from the ${f.heat_input} face`])
    if (f.heated_layer) {
      items.push([`${f.heated_layer.name} max / mean`, `${degC(f.heated_layer.max_k)} / ${degC(f.heated_layer.mean_k)} °C`])
      if (f.heated_layer.lumped_junction_k != null) items.push(['Lumped junction', `${degC(f.heated_layer.lumped_junction_k)} °C (case + P·R_jc)`])
    }
  }
  return (
    <>
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1 text-xs @xl:grid-cols-4">
        {items.map(([k, v]) => <div key={k} className="min-w-0"><dt className="text-fg-muted">{k}</dt><dd className="tabular-nums text-fg [overflow-wrap:anywhere]">{v}</dd></div>)}
      </dl>
      {f.footprints.length > 0 && (
        <table className="mt-3 w-full text-xs tabular-nums">
          <thead className="text-fg-muted"><tr>{['Footprint', 'Heat in', 'Mean', 'Max', 'Rise vs mean', 'Spreading R'].map((h, i) => <th key={h} className={`border-b border-line px-2 py-1 font-medium ${i ? 'whitespace-nowrap text-right' : 'text-left'}`}>{h}</th>)}</tr></thead>
          <tbody>
            {f.footprints.map((p) => (
              <tr key={p.ref}>
                <td className="border-b border-line px-2 py-1 text-fg">{p.name}<span className="ml-1 text-fg-subtle" title={p.coupling === 'heat_flow' ? 'Lumped heat flow imposed over the footprint' : 'Held at the lumped temperature of this part'}>{p.coupling === 'heat_flow' ? 'flux' : 'temp.'}{p.faces?.length ? ` · ${p.faces.map((x) => FACE_NAME[x.face]).join(', ')}` : ''}</span></td>
                <td className="border-b border-line px-2 py-1 text-right">{fmt(p.heat_in_w, 2)} W</td>
                <td className="border-b border-line px-2 py-1 text-right">{degC(p.mean_temperature_k)} °C</td>
                <td className="border-b border-line px-2 py-1 text-right">{degC(p.max_temperature_k)} °C</td>
                <td className="border-b border-line px-2 py-1 text-right">{p.rise_above_plate_mean_k >= 0 ? '+' : ''}{fmt(p.rise_above_plate_mean_k, 1)} K</td>
                <td className="border-b border-line px-2 py-1 text-right">{fmtSig(p.spreading_resistance_k_w, 3)} K/W{p.lumped_spreading_k_w !== null && <span className="block text-[11px] text-fg-subtle">lumped {fmtSig(p.lumped_spreading_k_w, 3)}</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  )
}

// ---------------------------------------------------------------------------------------
function LayerStack({ face, layers, onChange, depth, total, error, areaFrac, onAreaFrac, disabled, showCapacity = false }: {
  face: HeatInput; layers: LayerRow[]; onChange: (l: LayerRow[]) => void; depth: number; total: number; error: string | null
  areaFrac: number; onAreaFrac: (v: number) => void; disabled?: boolean
  /** transient: per-layer volumetric heat capacity (empty = the component material's) */
  showCapacity?: boolean
}) {
  const cols = showCapacity ? 'grid-cols-[minmax(0,1fr)_84px_84px_96px_60px_28px]' : 'grid-cols-[minmax(0,1fr)_84px_84px_60px_28px]'
  const set = (key: number, patch: Partial<LayerSpec>) => onChange(layers.map((l) => (l.key === key ? { ...l, ...patch } : patch.heated ? { ...l, heated: false } : l)))
  const add = (v: string) => {
    const p = LAYER_PRESETS.find((x) => x.value === v)
    if (!p) return
    const next = layers.map((l) => (p.layer.heated ? { ...l, heated: false } : l))
    onChange([...next, { ...p.layer, key: ++layerKey }])
  }
  const heated = layers.find((l) => l.heated)
  return (
    <fieldset className="rounded-xs border border-line p-2.5" disabled={disabled}>
      <legend className="px-1 text-xs text-fg-muted">Internal layers · from the {face} face inward</legend>
      {layers.length > 0 ? (
        <div role="table" aria-label="Internal layers" className="space-y-1.5">
          <div role="row" className={`grid ${cols} gap-1.5 text-[11px] text-fg-subtle`}>
            <span role="columnheader">Layer</span><span role="columnheader">Thickness</span><span role="columnheader">k</span>
            {showCapacity && <span role="columnheader" title="Volumetric heat capacity ρ·c_p; empty: the component material's">ρc_p</span>}
            <span role="columnheader">Heat</span><span role="columnheader" className="sr-only">Remove</span>
          </div>
          {layers.map((l, i) => (
            <div role="row" key={l.key} className={`grid ${cols} items-center gap-1.5`}>
              <TextField ariaLabel={`Layer ${i + 1} name`} value={l.name} onCommit={(v) => set(l.key, { name: v })} />
              <NumberField inline ariaLabel={`${l.name} thickness`} unit={U.mm} value={l.thickness_m} min={0} minExclusive digits={4}
                onCommit={(v) => v !== null && set(l.key, { thickness_m: v })} />
              <NumberField inline ariaLabel={`${l.name} conductivity`} unit={U.kWmK} value={l.k_w_mk} min={0} minExclusive digits={4}
                onCommit={(v) => v !== null && set(l.key, { k_w_mk: v })} />
              {showCapacity && (
                <NumberField inline ariaLabel={`${l.name} volumetric heat capacity`} unit={U.MJm3K} value={l.rho_cp_j_m3k ?? null} allowEmpty
                  min={0} minExclusive digits={3} placeholder="body" onCommit={(v) => set(l.key, { rho_cp_j_m3k: v })} />
              )}
              <button type="button" aria-pressed={!!l.heated} onClick={() => set(l.key, { heated: !l.heated })}
                title={l.heated ? 'The component power is generated in this layer (die). Click to clear.' : 'Generate the component power in this layer (die)'}
                className={`h-7 w-full rounded-xs border px-2 text-[11px] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent ${l.heated ? 'border-warn/50 bg-warn/10 text-warn' : 'border-line-strong text-fg-muted hover:bg-panel-2 hover:text-fg'}`}>
                {l.heated ? 'Heated' : 'Heat'}
              </button>
              <IconButton type="button" label={`Remove ${l.name}`} onClick={() => onChange(layers.filter((x) => x.key !== l.key))}><Icon.Trash size={12} /></IconButton>
            </div>
          ))}
          <div className={`text-[11px] tabular-nums ${error ? 'text-danger' : 'text-fg-subtle'}`} role={error ? 'alert' : undefined}>
            {error ?? `${fmt(total * 1e3, 3)} of ${fmt(depth * 1e3, 3)} mm; the rest is the component material.${heated ? ` Power generated in ${heated.name}.` : ' Power enters at the face.'}`}
          </div>
        </div>
      ) : (
        <p className="text-[11px] leading-snug text-fg-subtle">None: the body is one material. Add the tab, die attach and die to see die temperatures and how the tab spreads the heat.</p>
      )}
      <div className="mt-2 grid grid-cols-1 gap-2 @lg:grid-cols-[minmax(0,1fr)_minmax(0,160px)] @lg:items-end">
        <Select label="Add layer" value="" onChange={add} disabled={disabled || layers.length >= 8}
          options={[{ value: '', label: layers.length >= 8 ? 'Up to 8 layers' : 'Choose a layer…' }, ...LAYER_PRESETS.map(({ value, label }) => ({ value, label }))]} />
        <NumberField label="Heated area" unit={U.pct} value={areaFrac} min={1} max={100} digits={3}
          hint="Centred patch, same aspect ratio as the face" onCommit={(v) => onAreaFrac(v === null ? 1 : v)} />
      </div>
      <p className="mt-1.5 text-[11px] text-fg-subtle">Presets use typical conductivities; take thicknesses from the package drawing.{showCapacity ? ' Transient: layers without ρc_p take the component material\'s; the block total is scaled to the lumped heat capacity.' : ''}</p>
    </fieldset>
  )
}

function BlockViews({ f }: { f: SpatialResult }) {
  const [id, setId] = useState<SpatialSlice['id']>('top')
  const v = f.slices!.find((x) => x.id === id) ?? f.slices![0]
  const view = useMemo<SpatialResult>(() => {
    const h = f.stats.hotspot_3d_m!
    const nz = f.cells_3d![2]
    const z0 = f.slices!.find((x) => x.id === 'xz')!.origin_m[1]
    const k = Math.min(nz - 1, Math.floor(((h[2] - z0) / f.thickness_m) * nz)) // cell layer holding the hot spot
    const layer: Record<string, number> = { top: nz - 1, mid: Math.floor(nz / 2), bottom: 0 }
    const hot = v.id === 'xz' ? [h[0], h[2]] : v.id === 'yz' ? [h[1], h[2]] : layer[v.id] === k ? [h[0], h[1]] : null
    const fps = v.face ? f.footprints.flatMap((p) => (p.faces ?? []).filter((x) => x.face === v.face).map((x) => ({ ...p, rect_m: x.rect_m }))) : []
    return { ...f, ...v, footprints: fps, stats: { ...f.stats, hotspot_m: hot as [number, number] } }
  }, [f, v])
  return (
    <div>
      <div className="mb-1.5 flex flex-wrap items-center gap-2">
        <Segmented ariaLabel="Slice of the 3D field" size="sm" value={id} onChange={setId} options={SLICES} />
        <span className="text-[11px] text-fg-muted">{v.label}</span>
      </div>
      <FieldMap f={view} />
    </div>
  )
}

export function FieldMap({ f }: { f: SpatialResult }) {
  const [ref, W] = useWidth<HTMLDivElement>()
  const [probe, setProbe] = useState<{ i: number; j: number } | null>(null)
  const svgRef = useRef<SVGSVGElement>(null)
  const [lx, ly] = f.size_m
  const [nx, ny] = f.cells
  const LEG = 56, L = 34, B = 26, T = 6
  const availW = Math.max(120, W - LEG - L)
  let pw = availW, ph = (availW * ly) / lx
  const maxH = 340, minH = 110
  if (ph > maxH) { ph = maxH; pw = (ph * lx) / ly }
  if (ph < minH) ph = minH
  const ox = L + (availW - pw) / 2
  const H = ph + T + B
  const lo = f.stats.min_k, hi = Math.max(f.stats.max_k, f.stats.min_k + 1e-6)
  const url = useMemo(() => fieldDataUrl(f.temperature_k, lo, hi), [f, lo, hi])
  const sx = (xm: number) => ox + ((xm - f.origin_m[0]) / lx) * pw // absolute -> px
  const sy = (ym: number) => T + ph - ((ym - f.origin_m[1]) / ly) * ph
  const ci = (i: number) => ox + ((i + 0.5) / nx) * pw // cell index -> px
  const cj = (j: number) => T + ph - ((j + 0.5) / ny) * ph
  const levels = useMemo(() => niceTicks(lo - C0, hi - C0, 8).filter((v) => v + C0 > lo + 1e-9 && v + C0 < hi - 1e-9), [lo, hi])
  const isoSegs = useMemo(() => levels.map((v) => ({ v, segs: isolines(f.temperature_k, v + C0) })), [f, levels])
  const isoPath = (segs: [number, number, number, number][]) => segs.map(([a, b, c, d]) => `M${ci(a).toFixed(1)} ${cj(b).toFixed(1)}L${ci(c).toFixed(1)} ${cj(d).toFixed(1)}`).join('')
  const xt = niceTicks(f.origin_m[0] * 1e3, (f.origin_m[0] + lx) * 1e3, Math.max(3, Math.floor(pw / 70)))
  const yt = niceTicks(f.origin_m[1] * 1e3, (f.origin_m[1] + ly) * 1e3, Math.max(2, Math.floor(ph / 50)))
  const legT = niceTicks(lo - C0, hi - C0, 5)
  const legY = (k: number) => T + ph - ((k - lo) / (hi - lo)) * ph
  const hot = f.stats.hotspot_m

  const onMove = (e: React.PointerEvent) => {
    const r = svgRef.current!.getBoundingClientRect()
    const px = e.clientX - r.left, py = e.clientY - r.top
    const i = Math.floor(((px - ox) / pw) * nx), j = Math.floor(((T + ph - py) / ph) * ny)
    setProbe(i >= 0 && i < nx && j >= 0 && j < ny ? { i, j } : null)
  }
  const onKey = (e: React.KeyboardEvent) => {
    const step = e.shiftKey ? 5 : 1
    const p = probe ?? { i: Math.floor(nx / 2), j: Math.floor(ny / 2) }
    const mv: Record<string, [number, number]> = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] }
    if (e.key === 'Escape') { setProbe(null); return }
    if (e.key === 'Home' && hot) { // jump to the hot spot
      e.preventDefault()
      setProbe({ i: Math.min(nx - 1, Math.floor(((hot[0] - f.origin_m[0]) / lx) * nx)), j: Math.min(ny - 1, Math.floor(((hot[1] - f.origin_m[1]) / ly) * ny)) })
      return
    }
    const d = mv[e.key]
    if (!d) return
    e.preventDefault()
    setProbe({ i: Math.min(nx - 1, Math.max(0, p.i + d[0])), j: Math.min(ny - 1, Math.max(0, p.j + d[1])) })
  }
  const probeT = probe ? f.temperature_k[probe.j][probe.i] : null
  const probeX = probe ? f.origin_m[0] + f.x_m[probe.i] : 0, probeY = probe ? f.origin_m[1] + f.y_m[probe.j] : 0
  const muted = 'var(--color-fg-muted)'

  return (
    <div ref={ref}>
      <svg ref={svgRef} width={W} height={H} tabIndex={0} role="img" className="rounded-xs outline-none focus-visible:ring-2 focus-visible:ring-accent"
        aria-label={`Temperature field of ${f.name}: ${degC(lo)} to ${degC(hi)} °C${hot ? `, hot spot at ${f.plane_axes[0]} ${fmt(hot[0] * 1e3, 1)} mm, ${f.plane_axes[1]} ${fmt(hot[1] * 1e3, 1)} mm` : ''}. Focus and use the arrow keys to read temperatures${hot ? '; Home jumps to the hot spot' : ''}.`}
        onPointerMove={onMove} onPointerLeave={() => setProbe(null)} onKeyDown={onKey} onBlur={() => setProbe(null)}>
        {(f.removed_cells ?? 0) > 0 && (
          <>
            <defs>
              <pattern id={`cut-${f.target}`} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
                <line x1="0" y1="0" x2="0" y2="6" strokeWidth="1" style={{ stroke: 'var(--color-line-strong)' }} />
              </pattern>
            </defs>
            <rect x={ox} y={T} width={pw} height={ph} fill={`url(#cut-${f.target})`} />
          </>
        )}
        <image href={url} x={ox} y={T} width={pw} height={ph} preserveAspectRatio="none" style={{ imageRendering: nx >= 80 ? 'auto' : 'pixelated' }} />
        {isoSegs.map(({ v, segs }) => <path key={v} d={isoPath(segs)} fill="none" strokeWidth={0.75} style={{ stroke: 'var(--color-bg)', strokeOpacity: 0.55 }} pointerEvents="none" />)}
        {f.footprints.map((p) => {
          const x0 = sx(p.rect_m[0]), x1 = sx(p.rect_m[2]), y0 = sy(p.rect_m[3]), y1 = sy(p.rect_m[1])
          return (
            <g key={p.ref} pointerEvents="none">
              <rect x={x0} y={y0} width={x1 - x0} height={y1 - y0} fill="none" strokeWidth={2.5} style={{ stroke: 'var(--color-bg)', strokeOpacity: 0.6 }} />
              <rect x={x0} y={y0} width={x1 - x0} height={y1 - y0} fill="none" strokeWidth={1} strokeDasharray="4 3" style={{ stroke: 'var(--color-fg)' }} />
              {x1 - x0 > 30 && <text x={x0 + 3} y={y0 + 11} fontSize={10} fontWeight={500} paintOrder="stroke" strokeWidth={3} strokeLinejoin="round" style={{ fill: 'var(--color-fg)', stroke: 'var(--color-bg)' }}>{p.name.length > (x1 - x0) / 6 ? p.name.slice(0, Math.max(3, Math.floor((x1 - x0) / 6) - 1)) + '…' : p.name}</text>}
            </g>
          )
        })}
        {hot && <g pointerEvents="none">
          <circle cx={sx(hot[0])} cy={sy(hot[1])} r={5} fill="none" strokeWidth={3} style={{ stroke: 'var(--color-bg)' }} />
          <circle cx={sx(hot[0])} cy={sy(hot[1])} r={5} fill="none" strokeWidth={1.25} style={{ stroke: 'var(--color-fg)' }} />
        </g>}
        <rect x={ox} y={T} width={pw} height={ph} fill="none" style={{ stroke: 'var(--color-line-strong)' }} pointerEvents="none" />
        {probe && (
          <g pointerEvents="none">
            <line x1={ci(probe.i)} x2={ci(probe.i)} y1={T} y2={T + ph} strokeWidth={0.75} style={{ stroke: 'var(--color-fg)', strokeOpacity: 0.5 }} />
            <line x1={ox} x2={ox + pw} y1={cj(probe.j)} y2={cj(probe.j)} strokeWidth={0.75} style={{ stroke: 'var(--color-fg)', strokeOpacity: 0.5 }} />
            <circle cx={ci(probe.i)} cy={cj(probe.j)} r={3} strokeWidth={1.25} style={{ fill: probeT === null ? 'var(--color-bg)' : thermalColor((probeT - lo) / (hi - lo)), stroke: 'var(--color-fg)' }} />
          </g>
        )}
        {/* axes (mm, enclosure cavity coordinates) */}
        {xt.map((v) => <text key={`x${v}`} x={sx(v / 1e3)} y={T + ph + 13} fontSize={10} textAnchor="middle" style={{ fill: muted }}>{fmt(v, 0)}</text>)}
        <text x={ox + pw} y={T + ph + 24} fontSize={10} textAnchor="end" style={{ fill: 'var(--color-fg-subtle)' }}>{f.plane_axes[0]} (mm)</text>
        {yt.map((v) => <text key={`y${v}`} x={ox - 5} y={sy(v / 1e3)} fontSize={10} textAnchor="end" dominantBaseline="middle" style={{ fill: muted }}>{fmt(v, 0)}</text>)}
        <text x={ox - 5} y={T + ph + 24} fontSize={10} textAnchor="end" style={{ fill: 'var(--color-fg-subtle)' }}>{f.plane_axes[1]}</text>
        {/* legend: own range of this field */}
        <defs>
          <linearGradient id={`fg-${f.target}`} x1="0" y1="1" x2="0" y2="0">
            {[0, 1, 2, 3, 4, 5, 6].map((k) => <stop key={k} offset={k / 6} stopColor={thermalColor(k / 6)} />)}
          </linearGradient>
        </defs>
        <rect x={ox + pw + 12} y={T} width={10} height={ph} fill={`url(#fg-${f.target})`} />
        {legT.map((v) => (
          <g key={`l${v}`}>
            <line x1={ox + pw + 22} x2={ox + pw + 25} y1={legY(v + C0)} y2={legY(v + C0)} style={{ stroke: muted }} />
            <text x={ox + pw + 28} y={legY(v + C0)} fontSize={10} dominantBaseline="middle" style={{ fill: muted }}>{fmt(v, Math.abs(hi - lo) < 5 ? 1 : 0)}</text>
          </g>
        ))}
        <text x={ox + pw + 12} y={T + ph + 13} fontSize={10} style={{ fill: 'var(--color-fg-subtle)' }}>°C</text>
      </svg>
      <div className="mt-1 flex min-h-4 flex-wrap items-center gap-x-3 text-[11px] text-fg-muted" aria-live="polite">
        {probe ? (
          <span className="tabular-nums text-fg">{f.plane_axes[0]} {fmt(probeX * 1e3, 1)} mm · {f.plane_axes[1]} {fmt(probeY * 1e3, 1)} mm · <b className="font-medium">{probeT === null ? 'cut-out' : `${degC(probeT, 2)} °C`}</b></span>
        ) : <span>Hover the map, or focus it and use the arrow keys, to read temperatures{hot ? ' (Home: hot spot)' : ''}.</span>}
        <span className="ml-auto flex items-center gap-3 text-fg-subtle">
          {(f.removed_cells ?? 0) > 0 && <span className="flex items-center gap-1"><svg width="12" height="10" aria-hidden><rect x="0.5" y="0.5" width="11" height="9" fill={`url(#cut-${f.target})`} style={{ stroke: 'var(--color-line-strong)' }} /></svg>cut-out</span>}
          {f.footprints.length > 0 && <span className="flex items-center gap-1"><svg width="14" height="8" aria-hidden><line x1="0" y1="4" x2="14" y2="4" strokeWidth="1" strokeDasharray="4 3" style={{ stroke: 'var(--color-fg)' }} /></svg>footprint</span>}
          {hot && <span className="flex items-center gap-1"><svg width="10" height="10" aria-hidden><circle cx="5" cy="5" r="3.5" fill="none" strokeWidth="1.25" style={{ stroke: 'var(--color-fg)' }} /></svg>hot spot</span>}
          {levels.length > 1 && <span>isotherms every {fmt(levels[1] - levels[0], levels[1] - levels[0] < 1 ? 2 : 1)} K</span>}
        </span>
      </div>
    </div>
  )
}
