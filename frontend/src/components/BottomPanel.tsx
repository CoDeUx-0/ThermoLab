import { Fragment, useState } from 'react'
import { useStale, useWS } from '../store/workspace'
import type { EdgeResult, Issue } from '../types/results'
import { C0, fmt, fmtSig } from '../lib/units'
import { Empty, Icon, IconButton } from './ui'

type Tab = 'messages' | 'calcs' | 'nodes' | 'solver'

export function BottomPanel({ onCollapse }: { onCollapse: () => void }) {
  const [tab, setTab] = useState<Tab>('messages')
  const steady = useWS((s) => s.steady)
  const transient = useWS((s) => s.transient)
  const runError = useWS((s) => s.runError)
  const r = steady?.result
  const issues = [...(r?.issues ?? []), ...(transient?.result.issues ?? []).map((i) => ({ ...i, message: `[transient] ${i.message}` }))]
  const nErr = issues.filter((i) => i.severity === 'error').length + (runError ? 1 : 0)
  const nWarn = issues.filter((i) => i.severity === 'warning').length
  const tabs: { id: Tab; label: string; badge?: React.ReactNode }[] = [
    { id: 'messages', label: 'Messages', badge: (nErr || nWarn) ? <span className="ml-1.5 flex gap-1">{nErr > 0 && <span className="text-danger">{nErr}</span>}{nWarn > 0 && <span className="text-warn">{nWarn}</span>}</span> : null },
    { id: 'calcs', label: 'Calculations', badge: r?.edges ? <span className="ml-1.5 text-fg-subtle">{r.edges.length}</span> : null },
    { id: 'nodes', label: 'Thermal nodes', badge: r?.nodes ? <span className="ml-1.5 text-fg-subtle">{r.nodes.length}</span> : null },
    { id: 'solver', label: 'Solver log' },
  ]
  return (
    <section aria-label="Results and messages" className="flex h-full flex-col bg-panel">
      <div className="flex h-8 shrink-0 items-center border-b border-line pl-1 pr-1" role="tablist">
        {tabs.map((t) => (
          <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}
            className={`flex h-8 items-center px-3 text-xs font-medium ${tab === t.id ? 'text-fg shadow-[inset_0_-2px_0_#5b9bff]' : 'text-fg-muted hover:text-fg'}`}>
            {t.label}{t.badge}
          </button>
        ))}
        <div className="ml-auto"><IconButton label="Collapse panel" onClick={onCollapse}><Icon.Panel size={14} /></IconButton></div>
      </div>
      <div className="min-h-0 flex-1 overflow-auto" role="tabpanel">
        {tab === 'messages' && <Messages issues={issues} runError={runError} />}
        {tab === 'calcs' && <Calculations />}
        {tab === 'nodes' && <Nodes />}
        {tab === 'solver' && <SolverLog />}
      </div>
    </section>
  )
}

function Messages({ issues, runError }: { issues: Issue[]; runError: string | null }) {
  const select = useWS((s) => s.select)
  const project = useWS((s) => s.project)!
  const steady = useWS((s) => s.steady)
  const stale = useStale()
  if (!steady && !runError) return <Empty title="No simulation has been run">Run a steady-state analysis (Ctrl Enter) to see solver messages, warnings and assumptions here.</Empty>
  const order = { error: 0, warning: 1, info: 2 }
  const sorted = [...issues].sort((a, b) => order[a.severity] - order[b.severity])
  return (
    <ul className="divide-y divide-line text-sm">
      {runError && <li className="flex gap-2 px-3 py-2 text-danger"><Icon.Error size={14} /><span>{runError}</span></li>}
      {stale && <li className="flex gap-2 px-3 py-2 text-warn"><Icon.Warn size={14} /><span>Inputs have changed since the last run. Results shown are for the previous configuration.</span></li>}
      {steady?.result.status === 'converged' && issues.filter((i) => i.severity === 'error').length === 0 && (
        <li className="flex gap-2 px-3 py-2 text-ok"><Icon.Check size={14} /><span>
          Steady solution converged in {steady.result.solver.iterations} iteration{steady.result.solver.iterations === 1 ? '' : 's'};
          energy balance error {steady.result.summary.energy_balance_error.toExponential(1)}.</span></li>
      )}
      {sorted.map((i, k) => {
        // first referenced object the user can jump to (validation paths like "heat_sinks[0]" also resolve)
        const m = /^(heat_sinks|vents|fans)\[(\d+)\]/.exec(i.path ?? '')
        const byPath = m ? (project[m[1] as 'heat_sinks' | 'vents' | 'fans'][Number(m[2])] as { id: string; name: string } | undefined) : undefined
        const target = i.refs.map((r): { type: 'component' | 'heatsink' | 'fan' | 'vent'; id: string; name: string } | undefined => {
          const c = project.components.find((x) => x.id === r); if (c) return { type: 'component', id: c.id, name: c.name }
          const h = project.heat_sinks.find((x) => x.id === r); if (h) return { type: 'heatsink', id: h.id, name: h.name }
          const f = project.fans.find((x) => x.id === r); if (f) return { type: 'fan', id: f.id, name: f.name }
          return undefined
        }).find(Boolean) ?? (byPath && m ? { type: m[1] === 'heat_sinks' ? 'heatsink' as const : m[1] === 'vents' ? 'vent' as const : 'fan' as const, id: byPath.id, name: byPath.name } : undefined)
        return (
          <li key={k} className="flex gap-2 px-3 py-2">
            <span className={i.severity === 'error' ? 'text-danger' : i.severity === 'warning' ? 'text-warn' : 'text-info'}>
              {i.severity === 'error' ? <Icon.Error size={14} /> : i.severity === 'warning' ? <Icon.Warn size={14} /> : <Icon.Info size={14} />}
            </span>
            <span className="min-w-0 flex-1 text-fg">{i.message}
              <span className="ml-2 font-mono text-[11px] text-fg-subtle">{i.code}</span></span>
            {target && <button className="shrink-0 text-xs text-accent hover:underline" onClick={() => select({ type: target.type, id: target.id })}>Select {target.name}</button>}
          </li>
        )
      })}
    </ul>
  )
}

const KIND_LABEL: Record<string, string> = { convection: 'Convection', radiation: 'Radiation', conduction: 'Conduction', advection: 'Ventilation', resistance: 'Resistance', junction: 'Junction–case' }

function Calculations() {
  const steady = useWS((s) => s.steady)
  const [open, setOpen] = useState<string | null>(null)
  const [filter, setFilter] = useState('')
  const r = steady?.result
  if (!r || r.status !== 'converged') return <Empty title="No calculations yet">Every heat path in the solved network is listed here with its correlation, inputs and reference.</Empty>
  const edges = r.edges.filter((e) => (e.label + e.kind + (e.calc.model ?? '')).toLowerCase().includes(filter.toLowerCase()))
  return (
    <div>
      <div className="sticky top-0 z-10 flex items-center gap-2 border-b border-line bg-panel px-3 py-1.5">
        <Icon.Search size={12} />
        <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter heat paths" aria-label="Filter heat paths"
          className="w-64 bg-transparent text-xs outline-none placeholder:text-fg-subtle" style={{ outline: 'none' }} />
        <span className="ml-auto text-xs text-fg-subtle">Values at the converged state · Q positive A → B</span>
      </div>
      <table className="w-full text-xs tabular-nums">
        <thead className="sticky top-8 bg-panel text-fg-muted">
          <tr>{['Heat path', 'Mechanism', 'Model', 'h (W/m²K)', 'G (W/K)', 'R (K/W)', 'ΔT (K)', 'Q (W)'].map((h, i) => (
            <th key={h} className={`border-b border-line px-3 py-1.5 font-medium ${i >= 3 ? 'text-right' : 'text-left'}`}>{h}</th>))}</tr>
        </thead>
        <tbody>
          {edges.map((e) => (
            <Fragment key={e.id}>
              <tr className={`cursor-pointer hover:bg-panel-2 ${open === e.id ? 'bg-panel-2' : ''}`} onClick={() => setOpen(open === e.id ? null : e.id)}
                aria-expanded={open === e.id}>
                <td className="border-b border-line px-3 py-1 text-fg">
                  <span className="inline-flex items-center gap-1"><span className={`transition-transform ${open === e.id ? 'rotate-90' : ''}`}><Icon.Chevron size={10} /></span>{e.label}</span>
                  {e.calc.within_validity_range === false && <span className="ml-1.5 text-warn" title="Evaluated outside the correlation's validity range">⚠</span>}
                </td>
                <td className="border-b border-line px-3 py-1 text-fg-muted">{KIND_LABEL[e.kind] ?? e.kind}</td>
                <td className="max-w-[320px] truncate border-b border-line px-3 py-1 text-fg-muted" title={e.calc.model}>{e.calc.model}</td>
                <td className="border-b border-line px-3 py-1 text-right">{e.calc.h_w_m2k !== undefined ? fmtSig(e.calc.h_w_m2k) : e.calc.h_rad_w_m2k !== undefined ? fmtSig(e.calc.h_rad_w_m2k as number) : '—'}</td>
                <td className="border-b border-line px-3 py-1 text-right">{fmtSig(e.conductance_w_k)}</td>
                <td className="border-b border-line px-3 py-1 text-right">{fmtSig(e.resistance_k_w)}</td>
                <td className="border-b border-line px-3 py-1 text-right">{fmt(e.delta_t_k, 2)}</td>
                <td className="border-b border-line px-3 py-1 text-right text-fg">{fmt(e.heat_flow_w, 3)}</td>
              </tr>
              {open === e.id && <tr><td colSpan={8} className="border-b border-line bg-bg px-6 py-3"><CalcDetail e={e} /></td></tr>}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function CalcDetail({ e }: { e: EdgeResult }) {
  const inputs = (e.calc.inputs ?? {}) as Record<string, unknown>
  const faces = e.calc.faces as Record<string, unknown>[] | undefined
  return (
    <div className="grid gap-4 text-xs md:grid-cols-2">
      <div className="space-y-1.5">
        <div><span className="text-fg-muted">Formula </span><span className="font-mono text-fg">{e.calc.formula ?? '—'}</span></div>
        <div><span className="text-fg-muted">Reference </span><span className="text-fg">{e.calc.reference ?? '—'}</span></div>
        <div><span className="text-fg-muted">Nodes </span><span className="font-mono text-fg">{e.a} → {e.b}</span></div>
        {(e.calc.notes ?? []).length > 0 && <ul className="space-y-0.5 text-warn">{e.calc.notes!.map((n) => <li key={n}>⚠ {n}</li>)}</ul>}
      </div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-0.5">
        {Object.entries(inputs).filter(([, v]) => v !== null && typeof v !== 'object').map(([k, v]) => (
          <Fragment key={k}><dt className="text-fg-muted">{k}</dt><dd className="font-mono text-fg">{typeof v === 'number' ? fmtSig(v, 4) : String(v)}</dd></Fragment>
        ))}
        {Array.isArray(inputs.layers) && (inputs.layers as Record<string, unknown>[]).map((l, i) => (
          <Fragment key={i}><dt className="text-fg-muted">layer {i + 1}</dt><dd className="font-mono text-fg">{String(l.material)} · t {fmtSig(l.thickness_m as number)} m · k {fmtSig(l.k_w_mk as number)} · R {fmtSig(l.R_k_w as number)} K/W</dd></Fragment>
        ))}
      </dl>
      {faces && (
        <table className="md:col-span-2 w-full tabular-nums">
          <thead className="text-fg-muted"><tr>{['Face', 'Exposed area (mm²)', 'Correlation', 'Ra', 'Re', 'h (W/m²K)', 'In range'].map((h) => <th key={h} className="py-0.5 pr-3 text-left font-medium">{h}</th>)}</tr></thead>
          <tbody>{faces.map((f) => (
            <tr key={String(f.face)}>
              <td className="pr-3">{String(f.face)}</td><td className="pr-3">{fmt((f.exposed_area_m2 as number) * 1e6, 1)}</td>
              <td className="max-w-[360px] truncate pr-3 text-fg-muted" title={String(f.correlation)}>{String(f.correlation)}</td>
              <td className="pr-3">{fmtSig(f.rayleigh as number)}</td><td className="pr-3">{fmtSig(f.reynolds as number | null)}</td>
              <td className="pr-3">{fmtSig(f.h_w_m2k as number)}</td>
              <td className={f.within_validity_range ? 'text-ok' : 'text-warn'}>{f.within_validity_range ? 'yes' : 'extrapolated'}</td>
            </tr>))}
          </tbody>
        </table>
      )}
    </div>
  )
}

function Nodes() {
  const steady = useWS((s) => s.steady)
  const r = steady?.result
  if (!r || r.status !== 'converged') return <Empty title="No node temperatures yet" />
  return (
    <table className="w-full text-xs tabular-nums">
      <thead className="sticky top-0 bg-panel text-fg-muted"><tr>
        {['Node', 'Id', 'Type', 'Temperature (°C)', 'Heat source (W)', 'Capacitance (J/K)'].map((h, i) => <th key={h} className={`border-b border-line px-3 py-1.5 font-medium ${i >= 3 ? 'text-right' : 'text-left'}`}>{h}</th>)}
      </tr></thead>
      <tbody>{r.nodes.map((n) => (
        <tr key={n.id} className="hover:bg-panel-2">
          <td className="border-b border-line px-3 py-1 text-fg">{n.label}</td>
          <td className="border-b border-line px-3 py-1 font-mono text-fg-subtle">{n.id}</td>
          <td className="border-b border-line px-3 py-1 text-fg-muted">{n.boundary ? 'boundary (fixed)' : n.kind.replace('_', ' ')}</td>
          <td className="border-b border-line px-3 py-1 text-right text-fg">{fmt(n.temperature_k - C0, 2)}</td>
          <td className="border-b border-line px-3 py-1 text-right">{n.heat_w ? fmt(n.heat_w, 3) : '—'}</td>
          <td className="border-b border-line px-3 py-1 text-right">{n.capacitance_j_k ? fmtSig(n.capacitance_j_k) : '—'}</td>
        </tr>))}
      </tbody>
    </table>
  )
}

function SolverLog() {
  const steady = useWS((s) => s.steady)
  const transient = useWS((s) => s.transient)
  const lines: string[] = []
  if (steady) {
    const r = steady.result
    lines.push(`[${steady.created_at.slice(11, 19)}] ${steady.label} · engine ${steady.engine_version} · input ${steady.input_hash}`)
    if (r.status === 'converged') {
      lines.push(`  method: ${r.solver.method}`)
      lines.push(`  unknowns ${r.solver.unknowns}, conductors ${r.solver.conductors}, cond(A) = ${r.solver.condition_number.toExponential(2)}`)
      r.solver.history.forEach((h) => lines.push(`  iter ${String(h.iteration).padStart(3)}  max|ΔT| = ${h.max_delta_k.toExponential(3)} K   max residual = ${h.max_residual_w.toExponential(3)} W`))
      lines.push(`  ${r.solver.converged ? 'converged' : 'NOT CONVERGED'} · energy in ${r.summary.total_heat_w.toFixed(4)} W, out ${r.summary.heat_removed_w.toFixed(4)} W · ${(r.elapsed_s * 1000).toFixed(1)} ms`)
    } else lines.push(`  FAILED: ${r.message}`)
  }
  if (transient) {
    const r = transient.result
    lines.push(`[${transient.created_at.slice(11, 19)}] ${transient.label} · input ${transient.input_hash}`)
    if (r.status === 'converged') {
      lines.push(`  method: ${r.solver.method}; Δt ${r.solver.time_step_s} s, ${r.solver.steps} steps, fastest τ ${r.solver.fastest_time_constant_s.toFixed(2)} s, max Picard ${r.solver.max_picard_iterations}`)
      lines.push(`  ${(r.elapsed_s * 1000).toFixed(0)} ms`)
    } else lines.push(`  FAILED: ${r.message}`)
  }
  if (!lines.length) return <Empty title="Solver log is empty" />
  return <pre className="whitespace-pre-wrap p-3 font-mono text-[11px] leading-relaxed text-fg-muted">{lines.join('\n')}</pre>
}
