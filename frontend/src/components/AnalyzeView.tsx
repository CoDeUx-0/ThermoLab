import { useEffect, useMemo, useState } from 'react'
import { useStale, useWS } from '../store/workspace'
import { C0, degC, fmt, fmtDuration, fmtSig } from '../lib/units'
import { CanvasHost } from './CanvasHost'
import { AirflowChart } from './CoolingInspectors'
import { SpatialPanel } from './SpatialField'
import { ChartFrame, HBarChart, LegendItem, LineChart, SERIES_COLORS } from './charts'
import { Button, Empty, Icon, Select, StatusChip } from './ui'
import type { Project } from '../types/project'
import type { AirflowResult, Run, SteadyResult } from '../types/results'

export function AnalyzeView() {
  const steady = useWS((s) => s.steady)
  const run = useWS((s) => s.run)
  const running = useWS((s) => s.running)
  const stale = useStale()
  const r = steady?.result
  if (!steady || !r) {
    return <Empty title="No results to analyse yet">
      <p className="mb-3">Run a steady-state analysis to compute component temperatures.</p>
      <Button variant="primary" icon={<Icon.Play size={12} />} loading={running === 'steady'} onClick={() => run('steady')}>Run steady state</Button>
    </Empty>
  }
  if (r.status !== 'converged') {
    return <Empty title="The last steady run failed — no results are shown">
      <p>{r.message}</p><p className="mt-2">See the Messages panel for details.</p>
    </Empty>
  }
  return (
    <div className="flex h-full flex-col">
      <SummaryStrip r={r} stale={stale} />
      <div className="@container min-h-0 flex-1 overflow-y-auto @4xl:overflow-hidden">
        <div className="grid grid-cols-1 @4xl:h-full @4xl:grid-cols-[minmax(380px,46%)_1fr]">
        <div className="h-[380px] border-b border-line @4xl:h-auto @4xl:border-b-0 @4xl:border-r"><CanvasHost resultsMode /></div>
        <div className="min-h-0 space-y-3 p-3 @4xl:overflow-y-auto">
          <ComponentTemps r={r} />
          <HeatRemoval r={r} />
          <HeatSinks r={r} />
          <SpatialPanel />
          <Airflow r={r} />
          <Compare />
          <TransientPanel />
          <Assumptions r={r} />
        </div>
        </div>
      </div>
    </div>
  )
}

function SummaryStrip({ r, stale }: { r: SteadyResult; stale: boolean }) {
  const s = r.summary
  const hot = r.components.find((c) => c.id === s.hottest_component_id)
  const items: { label: string; value: string; unit?: string; tone?: string }[] = [
    { label: 'Hottest component', value: hot ? hot.name : '—' },
    { label: 'Peak temperature', value: hot ? degC(hot.junction_temperature_k ?? hot.case_temperature_k) : '—', unit: hot ? `°C ${hot.junction_temperature_k ? 'junction' : 'case'}` : '' },
    { label: 'Internal air', value: degC(s.air_temperature_k), unit: '°C' },
    { label: 'Ambient', value: degC(s.ambient_temperature_k), unit: '°C' },
    { label: 'Total heat', value: fmt(s.total_heat_w, 2), unit: 'W' },
    { label: 'Energy balance', value: s.energy_balance_error.toExponential(1), unit: 'rel. error' },
    { label: 'Limits', value: s.components_exceeded ? `${s.components_exceeded} exceeded` : s.components_approaching ? `${s.components_approaching} approaching` : 'all within',
      tone: s.components_exceeded ? 'text-danger' : s.components_approaching ? 'text-warn' : 'text-ok' },
  ]
  return (
    <div className="flex shrink-0 items-stretch overflow-x-auto border-b border-line bg-panel">
      {items.map((it) => (
        <div key={it.label} className="min-w-[120px] border-r border-line px-4 py-2">
          <div className="text-[11px] text-fg-muted">{it.label}</div>
          <div className={`truncate text-[15px] font-medium tabular-nums ${it.tone ?? 'text-fg'}`}>{it.value}{it.unit && <span className="ml-1 text-xs font-normal text-fg-muted">{it.unit}</span>}</div>
        </div>
      ))}
      {stale && <div className="flex items-center gap-1.5 px-4 text-xs text-warn"><Icon.Warn size={13} />Inputs changed — results are for the previous configuration</div>}
    </div>
  )
}

function ComponentTemps({ r }: { r: SteadyResult }) {
  const compareRun = useWS((s) => s.compareRun)
  const select = useWS((s) => s.select)
  const comps = [...r.components].sort((a, b) => (b.junction_temperature_k ?? b.case_temperature_k) - (a.junction_temperature_k ?? a.case_temperature_k))
  const base = compareRun?.result.status === 'converged' ? compareRun.result : null
  return (
    <ChartFrame title="Component temperatures" subtitle="Bar = lumped case/body estimate · white tick = junction (where R_jc is supplied) · red marker = limit"
      table={{ headers: ['Component', 'Power (W)', 'Case (°C)', 'Junction (°C)', 'Limit (°C)', 'Basis', 'Margin (K)', 'Status', ...(base ? ['Baseline case (°C)', 'Δ case (K)'] : [])],
        rows: comps.map((c) => {
          const b = base?.components.find((x) => x.id === c.id)
          return [c.name, fmt(c.power_w, 2), degC(c.case_temperature_k, 2), degC(c.junction_temperature_k, 2), degC(c.limit_k), c.limit_basis, fmt(c.margin_k, 1), c.status.replace('_', ' '),
            ...(base ? [degC(b?.case_temperature_k, 2), b ? fmt(c.case_temperature_k - b.case_temperature_k, 2) : '—'] : [])]
        }) }}>
      <HBarChart unit="°C" xLabel="Temperature" baseline={r.summary.ambient_temperature_k - C0}
        rows={comps.map((c) => ({
          label: c.name, value: c.case_temperature_k - C0, secondary: c.junction_temperature_k ? c.junction_temperature_k - C0 : null,
          limit: c.limit_k ? c.limit_k - C0 : null, tone: c.status === 'exceeded' ? 'danger' : c.status === 'approaching' ? 'warn' : null,
          compare: base?.components.find((x) => x.id === c.id) ? base.components.find((x) => x.id === c.id)!.case_temperature_k - C0 : null,
        }))}
        legend={<>
          <LegendItem swatch={<span className="h-2 w-3 rounded-[1px] bg-accent" />} label="case / body" />
          <LegendItem swatch={<span className="h-3 w-0.5 bg-fg" />} label="junction" />
          <LegendItem swatch={<span className="h-3 w-0.5 bg-danger" />} label="limit" />
          {base && <LegendItem swatch={<span className="h-2 w-3 border border-dashed border-fg-subtle" />} label={`baseline: ${compareRun!.label}`} />}
          <span className="text-fg-subtle">Axis starts at ambient.</span>
        </>} />
      <ul className="mt-3 divide-y divide-line border-t border-line">
        {comps.map((c) => (
          <li key={c.id}>
            <button onClick={() => select({ type: 'component', id: c.id })} className="flex w-full items-center gap-3 px-1 py-1.5 text-left text-xs hover:bg-panel-2">
              <span className="w-40 truncate text-fg">{c.name}</span>
              <StatusChip status={c.status} />
              <span className="ml-auto tabular-nums text-fg-muted">{c.margin_k !== null ? `${fmt(c.margin_k, 1)} K margin (${c.limit_basis})` : c.status === 'not_evaluated' ? 'junction limit needs R_jc' : 'no limit set'}</span>
            </button>
          </li>
        ))}
      </ul>
    </ChartFrame>
  )
}

function HeatRemoval({ r }: { r: SteadyResult }) {
  const [by, setBy] = useState<'mechanism' | 'path'>('mechanism')
  const total = r.summary.total_heat_w
  const groups = useMemo(() => {
    if (by === 'path') return [...r.heat_removal].sort((a, b) => b.heat_w - a.heat_w).map((h) => ({ label: h.label, value: h.heat_w }))
    const m = new Map<string, number>()
    r.heat_removal.forEach((h) => m.set(h.mechanism, (m.get(h.mechanism) ?? 0) + h.heat_w))
    return [...m.entries()].sort((a, b) => b[1] - a[1]).map(([label, value]) => ({ label, value }))
  }, [r, by])
  return (
    <ChartFrame title="Heat removal at the system boundary" subtitle={`Where the ${fmt(total, 2)} W leaves the enclosure (sum ${fmt(r.summary.heat_removed_w, 3)} W)`}
      actions={<Select ariaLabel="Group heat removal by" value={by} onChange={setBy} options={[{ value: 'mechanism', label: 'By mechanism' }, { value: 'path', label: 'By path' }]} />}
      table={{ headers: ['Path', 'Mechanism', 'Heat (W)', 'Share (%)'], rows: r.heat_removal.map((h) => [h.label, h.mechanism, fmt(h.heat_w, 4), fmt(total ? (100 * h.heat_w) / total : 0, 1)]) }}>
      <HBarChart unit="W" xLabel="Heat flow" baseline={0} format={(v) => `${fmt(v, 2)}`}
        rows={groups.map((g, i) => ({ label: g.label, value: g.value, color: by === 'mechanism' ? SERIES_COLORS[i % SERIES_COLORS.length] : '#5b9bff' }))} />
    </ChartFrame>
  )
}

// ---------------------------------------------------------------------------------------
type FullRun = Run<SteadyResult> & { project_snapshot?: Project }

function diffProjects(a: Project, b: Project): { path: string; from: string; to: string }[] {
  const out: { path: string; from: string; to: string }[] = []
  const skip = new Set(['id', 'name', 'description', 'created_at', 'updated_at', 'archived', 'illustrative'])
  const label = (path: string[]): string => {
    const [head, idx, ...rest] = path
    if ((head === 'components' || head === 'connections' || head === 'fans' || head === 'vents' || head === 'heat_sinks') && idx !== undefined) {
      const arr = (b as unknown as Record<string, { name: string }[]>)[head] ?? []
      const nm = arr[Number(idx)]?.name ?? `${head}[${idx}]`
      return `${nm} › ${rest.join('.')}`
    }
    return path.join(' › ')
  }
  const show = (v: unknown) => (typeof v === 'number' ? fmtSig(v, 4) : v === null ? '—' : typeof v === 'object' ? JSON.stringify(v).slice(0, 40) : String(v))
  const walk = (x: unknown, y: unknown, path: string[]) => {
    if (out.length > 40) return
    if (typeof x === 'object' && x && typeof y === 'object' && y && !Array.isArray(x) === !Array.isArray(y)) {
      if (Array.isArray(x) && Array.isArray(y) && x.length !== y.length) { out.push({ path: label(path), from: `${x.length} items`, to: `${y.length} items` }); return }
      const keys = new Set([...Object.keys(x), ...Object.keys(y)])
      keys.forEach((k) => { if (!(path.length === 0 && skip.has(k))) walk((x as Record<string, unknown>)[k], (y as Record<string, unknown>)[k], [...path, k]) })
    } else if (JSON.stringify(x) !== JSON.stringify(y)) out.push({ path: label(path), from: show(x), to: show(y) })
  }
  walk(a, b, [])
  return out
}

function Compare() {
  const runs = useWS((s) => s.runs)
  const steady = useWS((s) => s.steady) as FullRun | null
  const compareId = useWS((s) => s.compareId)
  const compareRun = useWS((s) => s.compareRun) as FullRun | null
  const setCompare = useWS((s) => s.setCompare)
  const loadRun = useWS((s) => s.loadRun)
  const steadyRuns = runs.filter((r) => r.type === 'steady' && r.status === 'converged')
  useEffect(() => {
    if (!compareId && steadyRuns.length > 1 && steady) {
      const other = steadyRuns.find((r) => r.id !== steady.id)
      if (other) setCompare(other.id)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [steadyRuns.length, steady?.id])
  if (steadyRuns.length < 2 || !steady) {
    return <ChartFrame title="Compare runs"><p className="text-xs text-fg-muted">Change a design parameter (airflow, enclosure material, dimensions…) and run again. Every run is stored with its full input snapshot so results can be compared side by side.</p></ChartFrame>
  }
  const a = compareRun?.result.status === 'converged' ? compareRun.result : null
  const b = steady.result
  const changes = compareRun?.project_snapshot && steady.project_snapshot ? diffProjects(compareRun.project_snapshot, steady.project_snapshot) : []
  const opts = steadyRuns.map((r) => ({ value: r.id, label: `${r.label} · ${new Date(r.created_at).toLocaleTimeString()}` }))
  return (
    <ChartFrame title="Compare runs" subtitle="Baseline → current (Δ = current − baseline)">
      <div className="mb-3 grid grid-cols-2 gap-2">
        <Select label="Baseline" value={compareId ?? ''} options={opts.filter((o) => o.value !== steady.id)} onChange={(v) => setCompare(v)} />
        <Select label="Current" value={steady.id} options={opts.filter((o) => o.value !== compareId)} onChange={(v) => loadRun(v)} />
      </div>
      {a && (
        <>
          <table className="w-full text-xs tabular-nums">
            <thead className="text-fg-muted"><tr>{['Node', 'Baseline (°C)', 'Current (°C)', 'Δ (K)'].map((h, i) => <th key={h} className={`border-b border-line px-2 py-1 font-medium ${i ? 'text-right' : 'text-left'}`}>{h}</th>)}</tr></thead>
            <tbody>
              {b.components.map((c) => {
                const o = a.components.find((x) => x.id === c.id)
                const tb = c.junction_temperature_k ?? c.case_temperature_k, ta = o ? (o.junction_temperature_k ?? o.case_temperature_k) : null
                const d = ta === null ? null : tb - ta
                return (
                  <tr key={c.id}>
                    <td className="border-b border-line px-2 py-1 text-fg">{c.name}<span className="ml-1 text-fg-subtle">{c.junction_temperature_k ? 'junction' : 'case'}</span></td>
                    <td className="border-b border-line px-2 py-1 text-right">{degC(ta, 1)}</td>
                    <td className="border-b border-line px-2 py-1 text-right text-fg">{degC(tb, 1)}</td>
                    <td className={`border-b border-line px-2 py-1 text-right font-medium ${d === null ? '' : d < -0.05 ? 'text-ok' : d > 0.05 ? 'text-danger' : 'text-fg-muted'}`}>{d === null ? 'new' : `${d > 0 ? '+' : ''}${fmt(d, 1)}`}</td>
                  </tr>
                )
              })}
              <tr><td className="px-2 py-1 text-fg">Internal air</td><td className="px-2 py-1 text-right">{degC(a.summary.air_temperature_k)}</td><td className="px-2 py-1 text-right text-fg">{degC(b.summary.air_temperature_k)}</td>
                <td className="px-2 py-1 text-right">{fmt(b.summary.air_temperature_k - a.summary.air_temperature_k, 1)}</td></tr>
            </tbody>
          </table>
          <div className="mt-3">
            <div className="mb-1 text-xs text-fg-muted">What changed in the inputs</div>
            {changes.length === 0 ? <p className="text-xs text-fg-subtle">No input differences — identical configuration.</p> : (
              <ul className="space-y-0.5 text-xs">
                {changes.slice(0, 12).map((c, i) => <li key={i} className="flex gap-2"><span className="min-w-0 flex-1 truncate text-fg-muted">{c.path}</span><span className="tabular-nums text-fg-subtle">{c.from}</span><span className="text-fg-subtle">→</span><span className="tabular-nums text-fg">{c.to}</span></li>)}
                {changes.length > 12 && <li className="text-fg-subtle">+ {changes.length - 12} more</li>}
              </ul>
            )}
          </div>
        </>
      )}
    </ChartFrame>
  )
}

function TransientPanel() {
  const tr = useWS((s) => s.transient)
  const stale = useStale('transient')
  const [show, setShow] = useState<'temps' | 'heat'>('temps')
  if (!tr) return null
  const r = tr.result
  if (r.status !== 'converged') return <ChartFrame title="Transient response"><p className="text-xs text-danger">{r.message}</p></ChartFrame>
  const tMin = r.times_s.map((t) => t / 60)
  const series = r.series.map((s, i) => ({ label: s.label, values: s.temperature_k.map((v) => v - C0), color: s.role === 'air' ? '#a3aab6' : SERIES_COLORS[i % SERIES_COLORS.length], dashed: s.role === 'junction' }))
  const thr = useWS.getState().project?.transient.threshold_k
  return (
    <ChartFrame title={`Transient response · ${tr.label}`} subtitle={`${r.solver.method} · Δt ${r.solver.time_step_s} s${stale ? ' · out of date' : ''}`}
      actions={<Select ariaLabel="Transient chart" value={show} onChange={setShow} options={[{ value: 'temps', label: 'Temperature vs time' }, { value: 'heat', label: 'Heat in vs out' }]} />}
      table={{ headers: ['Node', 'Final (°C)', 'Peak (°C)', 'Time to limit', 'Time to threshold'], rows: r.series.map((s) => [s.label, degC(s.final_k, 2), degC(s.max_k, 2), fmtDuration(s.time_to_limit_s), fmtDuration(s.time_to_threshold_s)]) }}>
      {show === 'temps' ? (
        <LineChart x={tMin} series={series} xLabel="Time" xUnit="min" yLabel="Temperature" yUnit="°C" height={260} xFormat={(v) => fmt(v, v < 10 ? 1 : 0)}
          hLines={thr ? [{ y: thr - C0, label: `threshold ${fmt(thr - C0, 0)} °C`, color: '#e8a640' }] : []} />
      ) : (
        <LineChart x={tMin} xLabel="Time" xUnit="min" yLabel="Heat rate" yUnit="W" height={260} xFormat={(v) => fmt(v, v < 10 ? 1 : 0)} yFormat={(v) => fmt(v, 1)}
          series={[{ label: 'Heat generated', values: r.heat_in_w, color: '#ef7d3c' }, { label: 'Heat removed at boundaries', values: r.heat_out_w, color: '#5b9bff' },
            { label: 'Rate of energy storage', values: r.heat_in_w.map((q, i) => q - r.heat_out_w[i]), color: '#a3aab6', dashed: true }]} />
      )}
      <table className="mt-3 w-full text-xs tabular-nums">
        <thead className="text-fg-muted"><tr>{['Node', 'Final', 'Peak', 'Time to limit', 'Time to threshold'].map((h, i) => <th key={h} className={`border-b border-line px-2 py-1 font-medium ${i ? 'text-right' : 'text-left'}`}>{h}</th>)}</tr></thead>
        <tbody>{r.series.map((s) => (
          <tr key={s.node_id}><td className="border-b border-line px-2 py-1 text-fg">{s.label}</td><td className="border-b border-line px-2 py-1 text-right">{degC(s.final_k)} °C</td>
            <td className="border-b border-line px-2 py-1 text-right">{degC(s.max_k)} °C</td><td className="border-b border-line px-2 py-1 text-right">{s.role === 'air' ? '—' : s.time_to_limit_s === null ? 'not reached' : fmtDuration(s.time_to_limit_s)}</td>
            <td className="border-b border-line px-2 py-1 text-right">{thr ? (s.time_to_threshold_s === null ? 'not reached' : fmtDuration(s.time_to_threshold_s)) : '—'}</td></tr>))}
        </tbody>
      </table>
    </ChartFrame>
  )
}

function HeatSinks({ r }: { r: SteadyResult }) {
  const select = useWS((s) => s.select)
  const sinks = r.heat_sinks ?? []
  if (!sinks.length) return null
  return (
    <ChartFrame title="Heat sinks" subtitle="Base temperature, fin-channel h and the resistance chain from source to air"
      table={{ headers: ['Heat sink', 'Base (°C)', 'Heat (W)', 'h (W/m²K)', 'Regime', 'η_f', 'η_o', 'Gap (mm)', 'Opt. gap (mm)', 'R contact', 'R TIM', 'R base', 'R spread', 'R conv (K/W)'],
        rows: sinks.map((h) => [h.name, degC(h.base_temperature_k, 2), fmt(h.heat_w, 3), fmtSig(h.h_w_m2k, 3), h.regime ?? '—', fmt(h.fin_efficiency, 3), fmt(h.overall_efficiency, 3),
          fmt(h.fin_spacing_m * 1e3, 2), h.optimum_spacing_m ? fmt(h.optimum_spacing_m * 1e3, 2) : '—', fmtSig(h.R_contact_k_w), fmtSig(h.R_tim_k_w), fmtSig(h.R_base_k_w), fmtSig(h.R_spreading_k_w), fmtSig(h.R_convection_k_w)]) }}>
      <ul className="divide-y divide-line">
        {sinks.map((h) => {
          const parts: [string, number, string][] = [['Contact', h.R_contact_k_w, 'var(--color-fg-subtle)'], ['Interface', h.R_tim_k_w, 'var(--color-info)'],
            ['Base', h.R_base_k_w, 'var(--color-ok)'], ['Spreading', h.R_spreading_k_w, 'var(--color-warn)'], ['Convection', h.R_convection_k_w ?? 0, 'var(--color-accent)']]
          const tot = parts.reduce((a, p) => a + Math.max(0, p[1]), 0) || 1
          return (
            <li key={h.id} className="py-2 first:pt-0 last:pb-0">
              <button onClick={() => select({ type: 'heatsink', id: h.id })} className="w-full rounded-xs text-left hover:bg-panel-2">
                <div className="flex items-baseline gap-3 text-xs">
                  <span className="font-medium text-fg">{h.name}</span>
                  <span className="tabular-nums text-fg">{degC(h.base_temperature_k)} °C base</span>
                  <span className="tabular-nums text-fg-muted">{fmt(h.heat_w, 2)} W · h {fmtSig(h.h_w_m2k, 3)} W/m²K · η_o {fmt(h.overall_efficiency, 2)}</span>
                  {!h.within_validity_range && <span className="ml-auto flex items-center gap-1 text-warn"><Icon.Warn size={11} />outside validated range</span>}
                </div>
                <div className="mt-1.5 flex h-2 overflow-hidden rounded-full bg-panel-2" role="img"
                  aria-label={`Resistance chain: ${parts.map(([k, v]) => `${k} ${fmtSig(v, 3)} K/W`).join(', ')}`}>
                  {parts.map(([k, v, c]) => <div key={k} style={{ width: `${(100 * Math.max(0, v)) / tot}%`, background: c }} />)}
                </div>
                <div className="mt-1 flex flex-wrap gap-x-3 text-[11px] text-fg-muted">
                  {parts.map(([k, v, c]) => <span key={k} className="flex items-center gap-1"><span className="h-1.5 w-1.5 rounded-full" style={{ background: c }} />{k} {fmtSig(v, 2)}</span>)}
                  <span className="text-fg-subtle">K/W · {h.regime}</span>
                </div>
              </button>
            </li>
          )
        })}
      </ul>
    </ChartFrame>
  )
}

function Airflow({ r }: { r: SteadyResult }) {
  const a = r.airflow && 'status' in r.airflow && r.airflow.status === 'ok' ? (r.airflow as AirflowResult) : null
  if (!a) return null
  const curve = a.fans.some((f) => f.mode === 'curve')
  const stackOn = a.stack_flow_m3_s !== undefined && (a.stack_flow_m3_s ?? 0) > 0
  if (!curve && !stackOn && !a.flow_path_defined) return null
  return (
    <ChartFrame title="Airflow" subtitle={curve ? 'Fan operating point = intersection of the fan and system curves (steady fan set)' : 'Flow path and ventilation'}
      table={{ headers: ['Fan', 'Mode', 'Enabled', 'Flow (CFM)', 'Free air (CFM)', 'Share (%)'],
        rows: a.fans.map((f) => [f.name, f.mode, f.enabled ? 'yes' : 'no', fmt(f.flow_m3_s / 4.71947e-4, 2), f.free_air_flow_m3_s ? fmt(f.free_air_flow_m3_s / 4.71947e-4, 2) : '—',
          f.free_air_flow_m3_s ? fmt((100 * f.flow_m3_s) / f.free_air_flow_m3_s, 0) : '—']) }}>
      {curve && <AirflowChart a={a} />}
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1 text-xs @xl:grid-cols-4">
        {[['Fan airflow', `${fmt(a.total_flow_m3_s * 3600, 1)} m³/h`], ['Static pressure', `${fmt(a.operating_pressure_pa, 1)} Pa`],
          ['Vent Cd·φ·A', `${fmt(a.vent_effective_area_m2 * 1e6, 0)} mm²`], ['Heat removed by fans', a.fan_ventilation_heat_w !== undefined ? `${fmt(a.fan_ventilation_heat_w, 2)} W` : '—'],
          ...(a.stack_flow_m3_s !== undefined ? (a.total_flow_m3_s > 0 ? [['Stack ventilation', 'inactive while fans run']]
            : [['Stack airflow', `${fmt((a.stack_flow_m3_s ?? 0) * 3600, 2)} m³/h`], ['Heat removed by stack', `${fmt(a.stack_heat_w ?? 0, 2)} W`]]) : [])].map(([k, v]) => (
          <div key={k}><dt className="text-fg-muted">{k}</dt><dd className="tabular-nums text-fg">{v}</dd></div>
        ))}
      </dl>
    </ChartFrame>
  )
}

function Assumptions({ r }: { r: SteadyResult }) {
  return (
    <ChartFrame title="Model assumptions and limitations" subtitle="Applies to every number on this page">
      <ul className="list-disc space-y-1 pl-4 text-xs text-fg-muted">{r.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
    </ChartFrame>
  )
}
