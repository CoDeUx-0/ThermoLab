// Inspectors for fans (fixed flow or fan curve), vent openings, plate-fin heat sinks and the
// enclosure flow path. Live fan operating point comes from POST /api/airflow (no thermal solve).
import { useState } from 'react'
import { useMaterials, useStale, useWS, newId } from '../store/workspace'
import { useAirflow } from '../store/airflow'
import { FACES, type FaceName, type Fan, type FanCurvePoint, type HeatSink, type Project, type Vent } from '../types/project'
import type { AirflowAnalysis, AirflowOk } from '../types/results'
import { CFM_M3S, U, degC, fmt, fmtSig } from '../lib/units'
import { FACE_NORMAL, IN_PLANE, cavity, finDirections, finGeometry, mountParts, ventEffectiveArea, VERTICAL_HINT, type Ax } from '../lib/cooling'
import { XYChart } from './charts'
import { Button, Grid, Icon, NumberField, ReadOnly, Section, Segmented, Select, Spinner, TextField, Toggle } from './ui'
import { materialOptions } from './Inspector'

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)
/** Illustrative static-pressure curve shape for a 40 mm axial fan (not a specific product). */
const DEMO_CURVE_CFM: [number, number][] = [[0, 28], [2, 22], [4, 15], [6, 7], [8, 0]]

function curveErrors(pts: FanCurvePoint[]): string[] {
  if (pts.length < 2) return ['A fan curve needs at least two points.']
  const s = [...pts].sort((a, b) => a.flow_m3_s - b.flow_m3_s)
  const e: string[] = []
  if (s.some((p) => p.flow_m3_s < 0 || p.pressure_pa < 0)) e.push('Flow and pressure must be non-negative.')
  if (new Set(s.map((p) => p.flow_m3_s)).size !== s.length) e.push('Flow values must be distinct.')
  if (s.some((p, i) => i > 0 && p.pressure_pa > s[i - 1].pressure_pa)) e.push('Static pressure must not increase with flow.')
  if (s[0].pressure_pa <= 0) e.push('Shut-off pressure (lowest-flow point) must be positive.')
  return e
}

// ---------------------------------------------------------------------------------------
export function FanInspector({ fan }: { fan: Fan }) {
  const update = useWS((s) => s.update)
  const select = useWS((s) => s.select)
  const set = (fn: (x: Fan) => void) => update((d) => { const x = d.fans.find((k) => k.id === fan.id); if (x) fn(x) })
  const over = fan.airflow_mode === 'manual' && fan.rated_free_air_flow_m3_s !== null && fan.operating_airflow_m3_s > fan.rated_free_air_flow_m3_s
  return (
    <div>
      <Section title="Fan" actions={
        <Button size="sm" variant="danger" icon={<Icon.Trash size={12} />} onClick={() => {
          update((d) => { d.fans = d.fans.filter((x) => x.id !== fan.id); delete d.transient.fan_schedules[fan.id] }); select({ type: 'none' })
        }}>Delete</Button>}>
        <TextField label="Name" value={fan.name} onCommit={(v) => set((x) => { x.name = v })} />
        <Toggle label="Enabled" checked={fan.enabled} onChange={(v) => set((x) => { x.enabled = v })} />
        <Select label="Inlet face (defines flow axis)" value={fan.face} options={FACES.map((f) => ({ value: f, label: cap(f) }))}
          onChange={(v) => set((x) => { x.face = v })} />
      </Section>
      <Section title="Airflow">
        <Segmented<'manual' | 'curve'> ariaLabel="Airflow model" value={fan.airflow_mode}
          onChange={(v) => set((x) => {
            x.airflow_mode = v
            if (v === 'curve' && x.curve.length === 0 && x.rated_free_air_flow_m3_s) {
              // start from a straight line through the datasheet free-air flow; the user replaces the shut-off pressure
              x.curve = [{ flow_m3_s: 0, pressure_pa: 20 }, { flow_m3_s: x.rated_free_air_flow_m3_s, pressure_pa: 0 }]
            }
          })}
          options={[{ value: 'manual', label: 'Fixed flow estimate' }, { value: 'curve', label: 'Fan curve' }]} />
        {fan.airflow_mode === 'manual' ? (
          <>
            <NumberField label="Installed operating airflow" unit={U.m3h} value={fan.operating_airflow_m3_s} min={0} digits={3} step={0.5}
              hint={`= ${fmt(fan.operating_airflow_m3_s / CFM_M3S, 2)} CFM. Your estimate at the system operating point; used directly.`}
              onCommit={(v) => set((x) => { x.operating_airflow_m3_s = v! })} />
            <NumberField label="Rated free-air flow (datasheet)" unit={U.m3h} value={fan.rated_free_air_flow_m3_s} min={0} digits={3} allowEmpty placeholder="unknown"
              onCommit={(v) => set((x) => { x.rated_free_air_flow_m3_s = v })} />
            {over && <p role="alert" className="flex gap-1.5 text-xs text-warn"><span className="shrink-0"><Icon.Warn size={12} /></span>Operating flow exceeds the free-air rating. Installed flow is normally lower because of pressure losses.</p>}
            <p className="text-xs text-fg-subtle">Switch to <b className="font-medium text-fg-muted">Fan curve</b> to compute the installed flow from the datasheet curve and the vent / flow-path resistance.</p>
          </>
        ) : <FanCurveEditor fan={fan} set={set} />}
        <NumberField label="Motor heat into internal air" unit={U.W} value={fan.heat_to_air_w} min={0} digits={3}
          onCommit={(v) => set((x) => { x.heat_to_air_w = v! })} />
      </Section>
      {fan.airflow_mode === 'curve' && <OperatingPointSection fanId={fan.id} />}
      <Section title="Drawing">
        <NumberField label="Diameter" unit={U.mm} value={fan.diameter_m} min={0} minExclusive digits={1}
          onCommit={(v) => set((x) => { x.diameter_m = v! })} />
        <p className="text-xs text-fg-subtle">Fan geometry is used for drawing only; it does not affect the thermal calculation.</p>
      </Section>
    </div>
  )
}

function FanCurveEditor({ fan, set }: { fan: Fan; set: (fn: (x: Fan) => void) => void }) {
  const [unit, setUnit] = useState<'cfm' | 'm3h'>('cfm')
  const fu = unit === 'cfm' ? U.cfm : U.m3h
  const errs = curveErrors(fan.curve)
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <span className="text-xs text-fg-muted">Static pressure curve (datasheet)</span>
        <Segmented<'cfm' | 'm3h'> ariaLabel="Flow unit" size="sm" value={unit} onChange={setUnit}
          options={[{ value: 'cfm', label: 'CFM' }, { value: 'm3h', label: 'm³/h' }]} />
      </div>
      {fan.curve.length > 0 && (
        <div role="table" aria-label="Fan curve points" className="space-y-1">
          <div role="row" className="grid grid-cols-[1fr_1fr_24px] gap-1.5 text-[11px] text-fg-subtle">
            <span role="columnheader">Flow ({fu.label})</span><span role="columnheader">Pressure (Pa)</span><span />
          </div>
          {fan.curve.map((pt, i) => (
            <div role="row" key={i} className="grid grid-cols-[1fr_1fr_24px] items-start gap-1.5">
              <NumberField inline ariaLabel={`Point ${i + 1} flow`} unit={{ ...fu, label: '' }} value={pt.flow_m3_s} min={0} digits={unit === 'cfm' ? 2 : 1}
                onCommit={(v) => set((x) => { x.curve[i].flow_m3_s = v! })} />
              <NumberField inline ariaLabel={`Point ${i + 1} static pressure`} unit={{ ...U.Pa, label: '' }} value={pt.pressure_pa} min={0} digits={2}
                onCommit={(v) => set((x) => { x.curve[i].pressure_pa = v! })} />
              <Button size="sm" variant="ghost" aria-label={`Remove point ${i + 1}`} icon={<Icon.Close size={11} />} className="mt-0.5 !px-1"
                disabled={fan.curve.length <= 2} title={fan.curve.length <= 2 ? 'A curve needs at least two points' : undefined}
                onClick={() => set((x) => { x.curve.splice(i, 1) })} />
            </div>
          ))}
        </div>
      )}
      <div className="flex flex-wrap gap-1.5">
        <Button size="sm" icon={<Icon.Plus size={12} />} onClick={() => set((x) => {
          const s = [...x.curve].sort((a, b) => a.flow_m3_s - b.flow_m3_s)
          const last = s[s.length - 1]
          if (!last) { x.curve = [{ flow_m3_s: 0, pressure_pa: 20 }, { flow_m3_s: 4 * CFM_M3S, pressure_pa: 0 }]; return }
          // insert midway in the widest gap so the new point never breaks monotonicity
          let k = 0
          for (let j = 1; j < s.length; j++) if (s[j].flow_m3_s - s[j - 1].flow_m3_s > s[k + 1].flow_m3_s - s[k].flow_m3_s) k = j - 1
          const a = s[k], b = s[k + 1] ?? a
          x.curve = [...s.slice(0, k + 1), { flow_m3_s: (a.flow_m3_s + b.flow_m3_s) / 2, pressure_pa: (a.pressure_pa + b.pressure_pa) / 2 }, ...s.slice(k + 1)]
        })}>Add point</Button>
        <Button size="sm" variant="ghost" onClick={() => set((x) => {
          x.curve = DEMO_CURVE_CFM.map(([q, p]) => ({ flow_m3_s: q * CFM_M3S, pressure_pa: p })); x.curve_density_kg_m3 = 1.2
          x.rated_free_air_flow_m3_s = 8 * CFM_M3S
        })}>{fan.curve.length ? 'Replace with' : 'Load'} illustrative 40 mm curve</Button>
      </div>
      {errs.length > 0 && <ul role="alert" className="space-y-0.5 text-xs text-danger">{errs.map((e) => <li key={e} className="flex gap-1.5"><span className="mt-px shrink-0"><Icon.Error size={12} /></span>{e}</li>)}</ul>}
      <NumberField label="Curve reference air density" unit={U.kgm3} value={fan.curve_density_kg_m3} min={0} minExclusive digits={3}
        hint="Density at which the datasheet curve was measured (standard air 1.2 kg/m³). Pressure is scaled by ρ/ρ_ref."
        onCommit={(v) => set((x) => { x.curve_density_kg_m3 = v! })} />
    </div>
  )
}

function OperatingPointSection({ fanId }: { fanId: string }) {
  const { data, loading, error } = useAirflow()
  const fanRes = data?.status === 'ok' ? data.fans.find((f) => f.id === fanId) : undefined
  return (
    <Section title="Operating point · calculated" actions={loading ? <Spinner /> : undefined}>
      <AirflowBody data={data} error={error} loading={loading} fanId={fanId} compact />
      {fanRes && data?.status === 'ok' && (
        <div className="space-y-1.5">
          <ReadOnly label="Installed flow" value={fmt(fanRes.flow_m3_s / CFM_M3S, 2)} unit={`CFM · ${fmt(fanRes.flow_m3_s * 3600, 1)} m³/h`} />
          <ReadOnly label="Static pressure" value={fmt(data.operating_pressure_pa, 2)} unit="Pa" />
          {fanRes.free_air_flow_m3_s ? <ReadOnly label="Share of free-air flow" value={fmt((100 * fanRes.flow_m3_s) / fanRes.free_air_flow_m3_s, 0)} unit="%"
            tone={fanRes.stalled ? 'warn' : undefined} /> : null}
          {!fanRes.enabled && <p className="text-xs text-fg-subtle">Fan is disabled: shown curve only; it delivers no flow in the steady solve.</p>}
        </div>
      )}
    </Section>
  )
}

/** Shared chart + states for the airflow analysis (inspector and Analyze view). */
export function AirflowBody({ data, error, loading, fanId, compact }: { data: AirflowAnalysis | null; error: string | null; loading: boolean; fanId?: string; compact?: boolean }) {
  if (error) return <p role="alert" className="flex gap-1.5 text-xs text-danger"><span className="mt-px shrink-0"><Icon.Error size={12} /></span>{error}</p>
  if (!data) return loading ? <p className="text-xs text-fg-subtle">Computing operating point…</p> : null
  if (data.status === 'failed') {
    return (
      <ul role="alert" className="space-y-1 text-xs text-danger">
        {data.issues.map((i) => <li key={i.message} className="flex gap-1.5"><span className="mt-px shrink-0"><Icon.Error size={12} /></span>{i.message}</li>)}
      </ul>
    )
  }
  return <AirflowChart a={data} fanId={fanId} height={compact ? 190 : 240} />
}

export function AirflowChart({ a, fanId, height = 240 }: { a: AirflowOk; fanId?: string; height?: number }) {
  const cfm = (q: number) => q / CFM_M3S
  const curveFans = a.fans.filter((f) => f.enabled && f.mode === 'curve' && f.curve)
  const series = [] as { label: string; points: [number, number][]; color: string; dashed?: boolean }[]
  if (a.fan_curve_combined && curveFans.length > 1) series.push({ label: 'Fans combined (parallel)', points: a.fan_curve_combined.map(([q, p]) => [cfm(q), p]), color: 'var(--color-accent)' })
  for (const f of a.fans.filter((x) => x.curve && (x.enabled || x.id === fanId))) {
    series.push({ label: `${f.name}${f.enabled ? '' : ' (off)'}`, points: f.curve!.map(([q, p]) => [cfm(q), p]), color: curveFans.length > 1 ? 'var(--color-info)' : 'var(--color-accent)', dashed: curveFans.length > 1 || !f.enabled })
  }
  if (a.flow_path_defined) series.push({ label: 'System (vents + K)', points: a.system_curve.map(([q, p]) => [cfm(q), p]), color: 'var(--color-warn)' })
  const sel = a.fans.find((f) => f.id === fanId)
  const free = sel?.free_air_flow_m3_s ?? (curveFans.length === 1 ? curveFans[0].free_air_flow_m3_s : undefined)
  const markers = a.total_flow_m3_s > 0 ? [{ x: cfm(a.total_flow_m3_s), y: a.operating_pressure_pa, label: `${fmt(cfm(a.total_flow_m3_s), 2)} CFM @ ${fmt(a.operating_pressure_pa, 1)} Pa`, color: 'var(--color-fg)' }] : []
  return (
    <div className="space-y-2">
      <XYChart series={series} markers={markers} xLabel="Airflow" xUnit="CFM" yLabel="Static pressure" yUnit="Pa" height={height}
        band={free ? { x0: 0, x1: 0.25 * cfm(free), label: 'stall risk' } : undefined}
        ariaLabel={`Fan and system curves. Operating point ${fmt(cfm(a.total_flow_m3_s), 2)} CFM at ${fmt(a.operating_pressure_pa, 1)} pascal.`} />
      {!a.flow_path_defined && <p className="flex gap-1.5 text-xs text-warn"><span className="mt-px shrink-0"><Icon.Warn size={12} /></span>No flow path: add vents or an additional resistance K.</p>}
      {a.notes.map((n) => <p key={n} className="text-xs text-fg-subtle">{n}</p>)}
      {a.fans.some((f) => f.stalled) && <p role="alert" className="flex gap-1.5 text-xs text-warn"><span className="mt-px shrink-0"><Icon.Warn size={12} /></span>Below 25 % of free-air flow: many axial fans stall here. Check the datasheet curve and open the flow path.</p>}
    </div>
  )
}

// ---------------------------------------------------------------------------------------
export function AirflowPathSection() {
  const af = useWS((s) => s.project!.airflow)
  const vents = useWS((s) => s.project!.vents)
  const update = useWS((s) => s.update)
  const area = vents.reduce((a, v) => a + ventEffectiveArea(v), 0)
  return (
    <Section title="Enclosure flow path">
      <ReadOnly label="Vent effective area Σ Cd·φ·A" value={fmt(area * 1e6, 1)} unit="mm²" />
      <NumberField label="Additional flow resistance K" unit={U.Kflow} value={af.additional_resistance_pa_s2_m6} min={0} digits={0}
        hint="Losses not represented by vents (filters, internal ducting): Δp = K·V̇². From measurement or a supplier; 0 if unknown."
        onCommit={(v) => update((d) => { d.airflow.additional_resistance_pa_s2_m6 = v! })} />
      <Toggle label="Model stack (buoyancy) ventilation" checked={af.stack_ventilation}
        hint="With vents at different heights and no fan flow, warm air leaves through the upper vents."
        onChange={(v) => update((d) => { d.airflow.stack_ventilation = v })} />
    </Section>
  )
}

// ---------------------------------------------------------------------------------------
export function VentInspector({ vent }: { vent: Vent }) {
  const p = useWS((s) => s.project)!
  const update = useWS((s) => s.update)
  const select = useWS((s) => s.select)
  const { data } = useAirflow()
  const set = (fn: (x: Vent) => void) => update((d) => { const x = d.vents.find((k) => k.id === vent.id); if (x) fn(x) })
  const cav = cavity(p)
  const [u, w] = IN_PLANE[vent.face]
  const c = vent.center_m ?? { x: cav.x / 2, y: cav.y / 2, z: cav.z / 2 }
  const role = data?.status === 'ok' && data.stack ? (data.stack.inlets.includes(vent.id) ? 'inlet (lower)' : data.stack.outlets.includes(vent.id) ? 'outlet (upper)' : null) : null
  const half = (ax: Ax, ext: number) => (v: number) => (v / 1000 - ext / 2 < -1e-9 || v / 1000 + ext / 2 > cav[ax] + 1e-9 ? 'Opening would extend past the face' : null)
  return (
    <div>
      <Section title="Vent opening" actions={
        <Button size="sm" variant="danger" icon={<Icon.Trash size={12} />} onClick={() => { update((d) => { d.vents = d.vents.filter((x) => x.id !== vent.id) }); select({ type: 'none' }) }}>Delete</Button>}>
        <TextField label="Name" value={vent.name} onCommit={(v) => set((x) => { x.name = v })} />
        <Select label="Face" value={vent.face} options={FACES.map((f) => ({ value: f, label: cap(f) }))}
          onChange={(f) => set((x) => {
            x.face = f
            const cc = x.center_m ?? { x: cav.x / 2, y: cav.y / 2, z: cav.z / 2 }
            const [a, b] = IN_PLANE[f]
            cc[a] = Math.min(Math.max(cc[a], x.width_m / 2), cav[a] - x.width_m / 2)
            cc[b] = Math.min(Math.max(cc[b], x.height_m / 2), cav[b] - x.height_m / 2)
            x.center_m = cc
          })} />
      </Section>
      <Section title="Geometry">
        <div className="text-xs text-fg-muted">Centre on the face (cavity coordinates)</div>
        <Grid>
          <NumberField label={u.toUpperCase()} unit={U.mm} value={c[u]} digits={1} validate={half(u, vent.width_m)}
            onCommit={(v) => set((x) => { x.center_m = { ...(x.center_m ?? c), [u]: v! } })} />
          <NumberField label={w.toUpperCase()} unit={U.mm} value={c[w]} digits={1} validate={half(w, vent.height_m)}
            onCommit={(v) => set((x) => { x.center_m = { ...(x.center_m ?? c), [w]: v! } })} />
        </Grid>
        <Grid>
          <NumberField label={`Width (along ${u.toUpperCase()})`} unit={U.mm} value={vent.width_m} min={0} minExclusive digits={1}
            onCommit={(v) => set((x) => { x.width_m = v! })} />
          <NumberField label={`Height (along ${w.toUpperCase()})`} unit={U.mm} value={vent.height_m} min={0} minExclusive digits={1}
            onCommit={(v) => set((x) => { x.height_m = v! })} />
        </Grid>
      </Section>
      <Section title="Flow">
        <NumberField label="Free-area ratio φ" unit={U.pct} value={vent.free_area_ratio} min={0} minExclusive max={100} digits={0} step={5}
          hint="Open fraction of the grille (perforations, louvres). From the grille drawing."
          onCommit={(v) => set((x) => { x.free_area_ratio = v! })} />
        <NumberField label="Discharge coefficient Cd" unit={U.none} value={vent.discharge_coefficient} min={0} minExclusive max={1} digits={2} step={0.05}
          hint="0.61 for a sharp-edged orifice; well-rounded openings approach 0.9–1."
          onCommit={(v) => set((x) => { x.discharge_coefficient = v! })} />
        <ReadOnly label="Effective area Cd·φ·A" value={fmt(ventEffectiveArea(vent) * 1e6, 1)} unit="mm²" />
        {role && <ReadOnly label="Stack ventilation role" value={role} />}
        {p.enclosure.faces[vent.face].type === 'fixed_temperature' && <p className="flex gap-1.5 text-xs text-warn"><span className="mt-px shrink-0"><Icon.Warn size={12} /></span>On a fixed-temperature face: the temperature is still imposed on the remaining area.</p>}
      </Section>
      <AirflowPathSection />
    </div>
  )
}

// ---------------------------------------------------------------------------------------
export function mountOptions(p: Project) {
  return [
    ...p.components.filter((c) => c.kind !== 'pcb').map((c) => ({ value: `component:${c.id}`, label: c.name, group: 'On a component (inside)' })),
    ...FACES.map((f) => ({ value: `wall:${f}`, label: `${cap(f)} wall (outside)`, group: 'On an enclosure wall' })),
  ]
}

export function HeatSinkInspector({ hs }: { hs: HeatSink }) {
  const p = useWS((s) => s.project)!
  const update = useWS((s) => s.update)
  const select = useWS((s) => s.select)
  const steady = useWS((s) => s.steady)
  const stale = useStale()
  const mats = useMaterials()
  const set = (fn: (x: HeatSink) => void) => update((d) => { const x = d.heat_sinks.find((k) => k.id === hs.id); if (x) fn(x) })
  const g = finGeometry(hs)
  const m = mats.find((x) => x.id === hs.material_id)
  const mp = mountParts(hs)
  const wall = mp.kind === 'wall'
  const face = (wall ? mp.ref : 'top') as FaceName
  const dirs = finDirections(hs.mount)
  const cav = cavity(p)
  const res = steady?.result.status === 'converged' ? steady.result.heat_sinks?.find((r) => r.id === hs.id) : undefined
  const [u, w] = IN_PLANE[face]
  const c = hs.center_m ?? { x: cav.x / 2, y: cav.y / 2, z: cav.z / 2 }
  const sideWall = wall && FACE_NORMAL[face] !== 'z'
  return (
    <div>
      <Section title="Heat sink" actions={
        <Button size="sm" variant="danger" icon={<Icon.Trash size={12} />} onClick={() => { deleteHeatSink(hs.id); select({ type: 'none' }) }}>Delete</Button>}>
        <TextField label="Name" value={hs.name} onCommit={(v) => set((x) => { x.name = v })} />
        <Select label="Mounted on" value={hs.mount} options={mountOptions(p)} onChange={(v) => set((x) => {
          x.mount = v
          const ok = finDirections(v)
          if (!ok.includes(x.fin_direction)) x.fin_direction = ok.includes('z') ? 'z' : ok[0]
          if (v.startsWith('wall:')) {
            const f = v.slice(5) as FaceName
            const [a, b] = IN_PLANE[f]
            const cc = x.center_m ?? { x: cav.x / 2, y: cav.y / 2, z: cav.z / 2 }
            cc[a] = Math.min(Math.max(cc[a], 0), cav[a]); cc[b] = Math.min(Math.max(cc[b], 0), cav[b])
            x.center_m = cc
          } else x.center_m = null
        })} />
        <Select label="Material" value={hs.material_id} options={materialOptions(mats)} onChange={(v) => set((x) => { x.material_id = v })} />
      </Section>
      <Section title="Fin array">
        <Select label="Fin channels run along" value={hs.fin_direction} options={dirs.map((d) => ({ value: d, label: `${d.toUpperCase()} axis${d === 'z' ? ' (vertical)' : ''}` }))}
          onChange={(v) => set((x) => { x.fin_direction = v })} />
        {sideWall && hs.fin_direction !== 'z' && <p className="flex gap-1.5 text-xs text-warn"><span className="mt-px shrink-0"><Icon.Warn size={12} /></span>{VERTICAL_HINT}</p>}
        <Grid>
          <NumberField label="Length (along channels)" unit={U.mm} value={hs.length_m} min={0} minExclusive digits={1} onCommit={(v) => set((x) => { x.length_m = v! })} />
          <NumberField label="Width (across fins)" unit={U.mm} value={hs.width_m} min={0} minExclusive digits={1} onCommit={(v) => set((x) => { x.width_m = v! })} />
          <NumberField label="Base thickness" unit={U.mm} value={hs.base_thickness_m} min={0} minExclusive digits={2} step={0.5} onCommit={(v) => set((x) => { x.base_thickness_m = v! })} />
          <NumberField label="Fin count" unit={U.none} value={hs.fin_count} min={2} digits={0}
            validate={(v) => (!Number.isInteger(v) ? 'Whole number' : v * hs.fin_thickness_m >= hs.width_m ? 'Fins do not fit across the base' : null)}
            onCommit={(v) => set((x) => { x.fin_count = Math.round(v!) })} />
          <NumberField label="Fin height" unit={U.mm} value={hs.fin_height_m} min={0} minExclusive digits={1} onCommit={(v) => set((x) => { x.fin_height_m = v! })} />
          <NumberField label="Fin thickness" unit={U.mm} value={hs.fin_thickness_m} min={0} minExclusive digits={2} step={0.1}
            validate={(v) => (hs.fin_count * v / 1000 >= hs.width_m ? 'Fins do not fit across the base' : null)}
            onCommit={(v) => set((x) => { x.fin_thickness_m = v! })} />
        </Grid>
        {wall && (
          <>
            <div className="text-xs text-fg-muted">Centre on the {face} face (cavity coordinates)</div>
            <Grid>
              <NumberField label={u.toUpperCase()} unit={U.mm} value={c[u]} digits={1} onCommit={(v) => set((x) => { x.center_m = { ...(x.center_m ?? c), [u]: v! } })} />
              <NumberField label={w.toUpperCase()} unit={U.mm} value={c[w]} digits={1} onCommit={(v) => set((x) => { x.center_m = { ...(x.center_m ?? c), [w]: v! } })} />
            </Grid>
          </>
        )}
        <ReadOnly label="Fin gap S" value={g.valid ? fmt(g.spacing * 1e3, 2) : '—'} unit="mm" tone={g.valid ? undefined : 'danger'} />
        <ReadOnly label="Total wetted area" value={g.valid ? fmt(g.totalArea * 1e4, 1) : '—'} unit="cm²" />
        {m && <ReadOnly label="Mass" value={fmt(g.solidVolume * m.density_kg_m3 * 1e3, 1)} unit="g" />}
      </Section>
      <Section title="Thermal interface">
        <Select label="Interface material" value={hs.interface.material_id ?? ''}
          options={[{ value: '', label: 'None (bare contact)', group: 'None' }, ...materialOptions(mats)]}
          onChange={(v) => set((x) => { x.interface.material_id = v || null; if (v && !(x.interface.thickness_m > 0)) x.interface.thickness_m = 1e-4 })} />
        {hs.interface.material_id && (
          <NumberField label="Interface thickness (bond line)" unit={U.mm} value={hs.interface.thickness_m} min={0} minExclusive digits={3} step={0.01}
            onCommit={(v) => set((x) => { x.interface.thickness_m = v! })} />
        )}
        <NumberField label="Contact resistance R″c" unit={U.m2KW} value={hs.interface.contact_resistance_m2k_w} min={0} digits={6}
          hint="Areal resistance of the interfaces; depends on flatness and clamping pressure."
          onCommit={(v) => set((x) => { x.interface.contact_resistance_m2k_w = v! })} />
      </Section>
      <Section title="Air flow over the fins">
        <Segmented<'auto' | 'manual'> ariaLabel="Approach velocity source" value={hs.flow}
          onChange={(v) => set((x) => { x.flow = v; if (v === 'manual' && x.approach_velocity_m_s === null) x.approach_velocity_m_s = 0.5 })}
          options={[{ value: 'auto', label: wall ? 'From external air' : 'From fan flow' }, { value: 'manual', label: 'Manual velocity' }]} />
        {hs.flow === 'manual'
          ? <NumberField label="Approach velocity" unit={U.ms} value={hs.approach_velocity_m_s} min={0} digits={2} step={0.1}
            hint="Velocity of the air arriving at the fins, e.g. from a local fan or a measurement."
            onCommit={(v) => set((x) => { x.approach_velocity_m_s = v })} />
          : <p className="text-xs text-fg-subtle">{wall ? 'Uses the environment’s external air velocity (taken along X); credited only if the channels run along X.' : 'Uses the enclosure-average fan velocity; credited only when the fan axis is aligned with the channels.'}</p>}
        <Toggle label="Ducted (no flow bypass)" checked={hs.ducted}
          hint="Ducted: all approach flow passes through the channels (accelerated by the open-area ratio). Unducted sinks lose flow around the fins; bypass itself is not modelled."
          onChange={(v) => set((x) => { x.ducted = v })} />
        {wall && (
          <>
            <Toggle label="Override emissivity" checked={hs.emissivity !== null} hint="Anodised ≈ 0.8; bare aluminium ≈ 0.05–0.1."
              onChange={(on) => set((x) => { x.emissivity = on ? (m?.emissivity ?? 0.8) : null })} />
            {hs.emissivity !== null && <NumberField label="Emissivity ε" unit={U.none} value={hs.emissivity} min={0} max={1} digits={2} step={0.05}
              onCommit={(v) => set((x) => { x.emissivity = v })} />}
          </>
        )}
      </Section>
      {res && (
        <Section title={stale ? 'Results · out of date' : 'Results · calculated'}>
          <div className={`space-y-1.5 ${stale ? 'opacity-60' : ''}`}>
            <ReadOnly label="Base temperature" value={degC(res.base_temperature_k)} unit="°C" />
            <ReadOnly label="Heat through the sink" value={fmt(res.heat_w, 2)} unit="W" />
            <ReadOnly label="h (fin channels)" value={fmtSig(res.h_w_m2k, 3)} unit="W/m²K" />
            <ReadOnly label="Regime" value={res.regime ?? '—'} />
            <ReadOnly label="Fin efficiency η_f · overall η_o" value={`${fmt(res.fin_efficiency, 3)} · ${fmt(res.overall_efficiency, 3)}`} />
            {res.optimum_spacing_m !== null && <ReadOnly label="Fin gap · natural-convection optimum" value={`${fmt(res.fin_spacing_m * 1e3, 2)} · ${fmt(res.optimum_spacing_m * 1e3, 2)}`} unit="mm" />}
            {res.channel_velocity_m_s !== null && <ReadOnly label="Channel velocity" value={fmt(res.channel_velocity_m_s, 2)} unit="m/s" />}
            <div className="pt-1 text-xs text-fg-muted">Resistance chain (K/W)</div>
            <ResistanceChain parts={[['Contact', res.R_contact_k_w], ['Interface', res.R_tim_k_w], ['Base', res.R_base_k_w], ['Spreading', res.R_spreading_k_w], ['Convection', res.R_convection_k_w ?? 0]]} />
            {!res.within_validity_range && <p className="flex gap-1.5 text-xs text-warn"><span className="mt-px shrink-0"><Icon.Warn size={12} /></span>Outside a correlation’s validated range: treat h as an estimate.</p>}
            {res.notes.map((n) => <p key={n} className="text-xs text-fg-subtle">{n}</p>)}
          </div>
        </Section>
      )}
    </div>
  )
}

function ResistanceChain({ parts }: { parts: [string, number][] }) {
  const total = parts.reduce((a, [, v]) => a + Math.max(0, v), 0) || 1
  const colors = ['var(--color-fg-subtle)', 'var(--color-info)', 'var(--color-ok)', 'var(--color-warn)', 'var(--color-accent)']
  return (
    <div>
      <div className="flex h-2 overflow-hidden rounded-full bg-panel-2" aria-hidden>
        {parts.map(([k, v], i) => <div key={k} style={{ width: `${(100 * Math.max(0, v)) / total}%`, background: colors[i] }} />)}
      </div>
      <ul className="mt-1.5 grid grid-cols-2 gap-x-3 gap-y-0.5 text-xs">
        {parts.map(([k, v], i) => (
          <li key={k} className="flex items-center gap-1.5"><span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: colors[i] }} aria-hidden />
            <span className="text-fg-muted">{k}</span><span className="ml-auto tabular-nums text-fg">{fmtSig(v, 3)}</span></li>
        ))}
      </ul>
    </div>
  )
}

// ---------------------------------------------------------------------------------------
// Commands
// ---------------------------------------------------------------------------------------
export function deleteHeatSink(id: string) {
  useWS.getState().update((d) => {
    d.heat_sinks = d.heat_sinks.filter((h) => h.id !== id)
    d.connections = d.connections.filter((cn) => cn.a !== `heatsink:${id}` && cn.b !== `heatsink:${id}`)
  })
}

export function addVent(face: FaceName = 'left') {
  const s = useWS.getState()
  const p = s.project
  if (!p) return
  const cav = cavity(p)
  const [a, b] = IN_PLANE[face]
  const id = newId('vent')
  const width = Math.min(0.04, cav[a] * 0.6), height = Math.min(0.01, cav[b] * 0.4)
  const centre = { x: cav.x / 2, y: cav.y / 2, z: cav.z / 2 }
  // a second vent defaults high on the opposite side so stack ventilation has two levels
  const second = p.vents.length > 0
  if (b === 'z') centre.z = second ? cav.z - height / 2 - 0.004 : height / 2 + 0.004
  s.update((d) => { d.vents.push({ id, name: `Vent ${d.vents.length + 1}`, face, center_m: centre, width_m: width, height_m: height, free_area_ratio: 0.5, discharge_coefficient: 0.61 }) })
  s.select({ type: 'vent', id })
}

export function addHeatSink() {
  const s = useWS.getState()
  const p = s.project
  if (!p) return
  const sel = s.selection
  const hostSel = sel.type === 'component' ? p.components.find((c) => c.id === sel.id && c.kind !== 'pcb') : undefined
  const host = hostSel ?? [...p.components].filter((c) => c.kind !== 'pcb' && c.power_w > 0 && !p.heat_sinks.some((h) => h.mount === `component:${c.id}`))
    .sort((x, y) => y.power_w - x.power_w)[0]
  const cav = cavity(p)
  const id = newId('hs')
  const r5 = (v: number) => Math.ceil(v / 0.005) * 0.005
  let hs: HeatSink
  if (host) {
    const size = Math.max(0.02, r5(Math.max(host.size_m.x, host.size_m.y)))
    const clearance = cav.z - (host.position_m.z + host.size_m.z)
    const finH = Math.max(0.003, Math.min(0.015, clearance - 0.003 - 0.002))
    hs = { id, name: `${host.name} heat sink`, mount: `component:${host.id}`, material_id: 'al-6061-t6', length_m: size, width_m: size,
      base_thickness_m: 0.003, fin_count: Math.max(2, Math.floor((size + 0.003) / 0.004)), fin_height_m: +finH.toFixed(4), fin_thickness_m: 0.001,
      fin_direction: p.fans.some((f) => f.enabled && FACE_NORMAL[f.face] === 'y') ? 'y' : 'x', center_m: null,
      interface: { material_id: 'tim-grease', thickness_m: 5e-5, contact_resistance_m2k_w: 0 }, emissivity: null, flow: 'auto', approach_velocity_m_s: null, ducted: false }
  } else {
    hs = { id, name: 'External heat sink', mount: 'wall:right', material_id: 'al-6061-anodised', length_m: Math.min(0.05, cav.z * 0.8), width_m: Math.min(0.05, cav.y * 0.6),
      base_thickness_m: 0.003, fin_count: 6, fin_height_m: 0.015, fin_thickness_m: 0.0015, fin_direction: 'z', center_m: { x: cav.x, y: cav.y / 2, z: cav.z / 2 },
      interface: { material_id: null, thickness_m: 0, contact_resistance_m2k_w: 0 }, emissivity: null, flow: 'auto', approach_velocity_m_s: null, ducted: false }
  }
  s.update((d) => { d.heat_sinks.push(hs) })
  s.select({ type: 'heatsink', id })
}
