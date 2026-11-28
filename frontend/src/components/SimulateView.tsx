import { useStale, useWS } from '../store/workspace'
import { useValidation } from '../store/validation'
import { C0, U, fmt, fmtDuration, fmtSig } from '../lib/units'
import { Button, Icon, NumberField, Select, Spinner } from './ui'
import { LineChart } from './charts'
import type { Issue } from '../types/results'

function Card({ title, subtitle, children, actions }: { title: string; subtitle?: string; children: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <section className="rounded-sm border border-line bg-panel">
      <header className="flex items-start justify-between gap-3 border-b border-line px-4 py-2.5">
        <div><h2 className="text-sm font-medium text-fg">{title}</h2>{subtitle && <p className="text-xs text-fg-muted">{subtitle}</p>}</div>
        {actions}
      </header>
      <div className="space-y-3 p-4">{children}</div>
    </section>
  )
}

export function IssueList({ issues, max = 50 }: { issues: Issue[]; max?: number }) {
  const select = useWS((s) => s.select)
  const project = useWS((s) => s.project)!
  return (
    <ul className="space-y-1.5">
      {issues.slice(0, max).map((i, k) => {
        const comp = i.refs.map((r) => project.components.find((c) => c.id === r)).find(Boolean)
        return (
          <li key={k} className="flex gap-2 text-xs">
            <span className={i.severity === 'error' ? 'text-danger' : i.severity === 'warning' ? 'text-warn' : 'text-info'}>
              {i.severity === 'error' ? <Icon.Error size={13} /> : i.severity === 'warning' ? <Icon.Warn size={13} /> : <Icon.Info size={13} />}
            </span>
            <span className="flex-1 text-fg">{i.message}</span>
            {comp && <button onClick={() => select({ type: 'component', id: comp.id })} className="shrink-0 text-accent hover:underline">Select</button>}
          </li>
        )
      })}
    </ul>
  )
}

export function SimulateView() {
  const p = useWS((s) => s.project)!
  const update = useWS((s) => s.update)
  const run = useWS((s) => s.run)
  const running = useWS((s) => s.running)
  const steady = useWS((s) => s.steady)
  const transient = useWS((s) => s.transient)
  const select = useWS((s) => s.select)
  const setMode = useWS((s) => s.setMode)
  const staleS = useStale('steady')
  const staleT = useStale('transient')
  const v = useValidation()
  const errors = v.issues.filter((i) => i.severity === 'error')
  const others = v.issues.filter((i) => i.severity !== 'error')
  const blocked = errors.length > 0
  const tc = p.transient
  const env = p.environment

  return (
    <div className="h-full overflow-y-auto bg-bg">
      <div className="mx-auto grid max-w-[1280px] gap-4 p-5 xl:grid-cols-2">
        <div className="space-y-4">
          <Card title="Pre-run checks" subtitle="Live validation of the current inputs by the engine"
            actions={v.pending ? <span className="flex items-center gap-1.5 text-xs text-fg-muted"><Spinner />checking</span>
              : errors.length ? <span className="text-xs text-danger">{errors.length} error{errors.length > 1 ? 's' : ''}</span>
              : <span className="flex items-center gap-1 text-xs text-ok"><Icon.Check size={12} />Ready to solve</span>}>
            {v.error && <p className="text-xs text-danger">{v.error}</p>}
            {errors.length === 0 && others.length === 0 && !v.pending && <p className="text-xs text-fg-muted">No issues found. The model is fully determined.</p>}
            {errors.length > 0 && <IssueList issues={errors} />}
            {others.length > 0 && <IssueList issues={others} />}
          </Card>

          <Card title="Steady-state analysis" subtitle="Thermal equilibrium under constant power and boundary conditions"
            actions={<Button variant="primary" icon={<Icon.Play size={12} />} loading={running === 'steady'} disabled={blocked || !!running}
              title={blocked ? 'Resolve input errors first' : 'Run steady state (Ctrl Enter)'} onClick={() => run('steady')}>Run steady state</Button>}>
            <p className="text-xs text-fg-muted">Assembles the nodal energy balance Σ G·ΔT = Q and solves it directly (LU). Natural convection, radiation and
              temperature-dependent conductivity make G depend on T, so the system is re-solved by Picard iteration until max |ΔT| falls below the tolerance.</p>
            <div className="grid grid-cols-3 gap-2">
              <NumberField label="Tolerance" unit={U.K} value={p.solver.tolerance_k} min={0} minExclusive digits={9} step={0.000001}
                onCommit={(x) => update((d) => { d.solver.tolerance_k = x! })} />
              <NumberField label="Max iterations" unit={U.none} value={p.solver.max_iterations} min={1} max={10000} digits={0}
                validate={(x) => (Number.isInteger(x) ? null : 'Whole number')} onCommit={(x) => update((d) => { d.solver.max_iterations = x! })} />
              <NumberField label="Relaxation ω" unit={U.none} value={p.solver.relaxation} min={0} minExclusive max={1} digits={2} step={0.05}
                onCommit={(x) => update((d) => { d.solver.relaxation = x! })} />
            </div>
            {steady && (
              <div className={`rounded-xs border border-line p-3 ${staleS ? 'opacity-70' : ''}`}>
                <div className="mb-2 flex items-center justify-between text-xs">
                  <span className="text-fg">{steady.label} · {new Date(steady.created_at).toLocaleTimeString()}</span>
                  {staleS ? <span className="text-warn">Out of date</span> : steady.result.status === 'converged' ? <span className="text-ok">Converged</span> : <span className="text-danger">Failed</span>}
                </div>
                {steady.result.status === 'converged' ? (
                  <>
                    <div className="mb-3 grid grid-cols-4 gap-3 text-xs">
                      <Stat label="Iterations" value={String(steady.result.solver.iterations)} />
                      <Stat label="Energy error" value={steady.result.summary.energy_balance_error.toExponential(1)} />
                      <Stat label="Max residual" value={`${fmtSig(steady.result.solver.max_node_residual_w, 2)} W`} />
                      <Stat label="Solve time" value={`${(steady.result.elapsed_s * 1000).toFixed(1)} ms`} />
                    </div>
                    {steady.result.solver.history.length > 1 ? (
                      <LineChart x={steady.result.solver.history.map((h) => h.iteration)} logY height={180}
                        series={[{ label: 'max |ΔT| between iterations', values: steady.result.solver.history.map((h) => h.max_delta_k) },
                          { label: 'max nodal residual (W)', values: steady.result.solver.history.map((h) => h.max_residual_w), dashed: true, color: '#a3aab6' }]}
                        hLines={[{ y: steady.result.solver.tolerance_k, label: 'tolerance', color: '#45c08f' }]}
                        xLabel="Iteration" xUnit="–" yLabel="Change" yUnit="K · W" />
                    ) : <p className="text-xs text-fg-muted">Linear network: solved directly in one step.</p>}
                    <div className="mt-2 flex justify-end"><Button size="sm" onClick={() => setMode('analyze')}>Open analysis <Icon.Chevron size={12} /></Button></div>
                  </>
                ) : <p className="text-xs text-danger">{steady.result.message}</p>}
              </div>
            )}
          </Card>

          <Card title="Boundary conditions" subtitle="Summary — edit in the inspector"
            actions={<div className="flex gap-1"><Button size="sm" onClick={() => select({ type: 'environment' })}>Environment</Button><Button size="sm" onClick={() => select({ type: 'enclosure' })}>Faces</Button></div>}>
            <dl className="grid grid-cols-2 gap-x-6 gap-y-1.5 text-xs">
              <dt className="text-fg-muted">Ambient</dt><dd className="text-right tabular-nums">{fmt(env.ambient_temperature_k - C0, 1)} °C</dd>
              <dt className="text-fg-muted">Radiation</dt><dd className="text-right">{env.radiation_enabled ? `on · T_sur ${env.surroundings_temperature_k ? fmt(env.surroundings_temperature_k - C0, 1) + ' °C' : '= ambient'}` : 'off'}</dd>
              <dt className="text-fg-muted">External convection</dt><dd className="text-right">{env.external_convection.mode === 'manual' ? `manual h = ${env.external_convection.h_manual_w_m2k}` : env.external_air_velocity_m_s > 0 ? `mixed, ${env.external_air_velocity_m_s} m/s` : 'natural (still air)'}</dd>
              <dt className="text-fg-muted">Internal convection</dt><dd className="text-right">{env.internal_convection.mode === 'manual' ? `manual h = ${env.internal_convection.h_manual_w_m2k}` : 'correlation'}</dd>
              <dt className="text-fg-muted">Ventilation</dt><dd className="text-right tabular-nums">{fmt(p.fans.filter((f) => f.enabled).reduce((a, f) => a + f.operating_airflow_m3_s, 0) * 3600, 2)} m³/h</dd>
              {Object.entries(p.enclosure.faces).map(([f, b]) => (
                <div key={f} className="contents"><dt className="capitalize text-fg-muted">Face {f}</dt><dd className="text-right">{b.type === 'fixed_temperature' ? `fixed ${fmt((b.temperature_k ?? 0) - C0, 1)} °C` : b.type}</dd></div>
              ))}
            </dl>
          </Card>
        </div>

        <div className="space-y-4">
          <Card title="Transient analysis" subtitle="Lumped capacitance, backward (implicit) Euler"
            actions={<Button variant="primary" icon={<Icon.Wave size={12} />} loading={running === 'transient'} disabled={blocked || !!running}
              title={blocked ? 'Resolve input errors first' : undefined} onClick={() => run('transient')}>Run transient</Button>}>
            <p className="text-xs text-fg-muted">Solves C·dT/dt = Q_in − Q_out with C = ρ·cp·V per node. Backward Euler is unconditionally stable but first-order accurate:
              keep Δt well below the fastest time constant for accuracy.</p>
            <div className="grid grid-cols-2 gap-2">
              <NumberField label="Duration" unit={U.min} value={tc.duration_s} min={0} minExclusive digits={2}
                onCommit={(x) => update((d) => { d.transient.duration_s = x! })} />
              <NumberField label="Time step Δt" unit={U.s} value={tc.time_step_s} min={0} minExclusive digits={3}
                validate={(x) => (x > tc.duration_s ? 'Longer than the duration' : tc.duration_s / x > 200000 ? 'Too many steps (> 200 000)' : null)}
                onCommit={(x) => update((d) => { d.transient.time_step_s = x! })} />
              <NumberField label="Initial temperature" unit={U.degC} value={tc.initial_temperature_k} min={-273.15} minExclusive digits={2} allowEmpty placeholder="= ambient"
                onCommit={(x) => update((d) => { d.transient.initial_temperature_k = x })} />
              <NumberField label="Report time to reach" unit={U.degC} value={tc.threshold_k} min={-273.15} minExclusive digits={1} allowEmpty placeholder="none"
                onCommit={(x) => update((d) => { d.transient.threshold_k = x })} />
            </div>
            <p className="text-xs text-fg-subtle">{Math.ceil(tc.duration_s / tc.time_step_s).toLocaleString()} steps.</p>
          </Card>

          <Card title="Heat-load schedule" subtitle="Piecewise-constant power per component (transient only)">
            {p.components.filter((c) => c.power_w > 0 || p.transient.power_schedules[c.id]).length === 0 && <p className="text-xs text-fg-subtle">No heat-generating components.</p>}
            {p.components.filter((c) => c.power_w > 0 || p.transient.power_schedules[c.id]).map((c) => {
              const steps = p.transient.power_schedules[c.id] ?? []
              return (
                <div key={c.id} className="rounded-xs border border-line p-2.5">
                  <div className="mb-2 flex items-center justify-between">
                    <span className="text-sm text-fg">{c.name}</span>
                    <span className="text-xs text-fg-muted">{steps.length ? `${steps.length} step${steps.length > 1 ? 's' : ''}` : `constant ${fmt(c.power_w, 2)} W`}</span>
                  </div>
                  {steps.map((s, i) => (
                    <div key={i} className="mb-1.5 grid grid-cols-[1fr_1fr_auto] items-start gap-2">
                      <NumberField ariaLabel={`${c.name} step ${i + 1} time`} unit={U.s} value={s.time_s} min={0} digits={1} inline
                        onCommit={(x) => update((d) => { d.transient.power_schedules[c.id][i].time_s = x! })} />
                      <NumberField ariaLabel={`${c.name} step ${i + 1} power`} unit={U.W} value={s.power_w} min={0} digits={3} inline
                        onCommit={(x) => update((d) => { d.transient.power_schedules[c.id][i].power_w = x! })} />
                      <Button size="sm" variant="ghost" aria-label="Remove step" icon={<Icon.Close size={11} />}
                        onClick={() => update((d) => { d.transient.power_schedules[c.id].splice(i, 1); if (!d.transient.power_schedules[c.id].length) delete d.transient.power_schedules[c.id] })} />
                    </div>
                  ))}
                  <Button size="sm" variant="ghost" icon={<Icon.Plus size={12} />} onClick={() => update((d) => {
                    const arr = d.transient.power_schedules[c.id] ?? (d.transient.power_schedules[c.id] = [])
                    const last = arr[arr.length - 1]
                    arr.push({ time_s: last ? Math.min(last.time_s + 600, d.transient.duration_s) : 0, power_w: last ? last.power_w : c.power_w })
                  })}>Add step</Button>
                </div>
              )
            })}
            {p.fans.map((f) => {
              const steps = p.transient.fan_schedules[f.id] ?? []
              return (
                <div key={f.id} className="rounded-xs border border-line p-2.5">
                  <div className="mb-2 flex items-center justify-between"><span className="text-sm text-fg">{f.name}</span>
                    <span className="text-xs text-fg-muted">{steps.length ? `${steps.length} switch${steps.length > 1 ? 'es' : ''}` : f.enabled ? 'on throughout' : 'off throughout'}</span></div>
                  {steps.map((s, i) => (
                    <div key={i} className="mb-1.5 grid grid-cols-[1fr_1fr_auto] items-start gap-2">
                      <NumberField ariaLabel={`${f.name} switch ${i + 1} time`} unit={U.s} value={s.time_s} min={0} digits={1} inline
                        onCommit={(x) => update((d) => { d.transient.fan_schedules[f.id][i].time_s = x! })} />
                      <Select ariaLabel={`${f.name} switch ${i + 1} state`} value={s.enabled ? 'on' : 'off'} options={[{ value: 'on', label: 'Switch on' }, { value: 'off', label: 'Switch off' }]}
                        onChange={(x) => update((d) => { d.transient.fan_schedules[f.id][i].enabled = x === 'on' })} />
                      <Button size="sm" variant="ghost" aria-label="Remove switch" icon={<Icon.Close size={11} />}
                        onClick={() => update((d) => { d.transient.fan_schedules[f.id].splice(i, 1); if (!d.transient.fan_schedules[f.id].length) delete d.transient.fan_schedules[f.id] })} />
                    </div>
                  ))}
                  <Button size="sm" variant="ghost" icon={<Icon.Plus size={12} />} onClick={() => update((d) => {
                    const arr = d.transient.fan_schedules[f.id] ?? (d.transient.fan_schedules[f.id] = [])
                    arr.push({ time_s: Math.min(600 * (arr.length + 1), d.transient.duration_s), enabled: !(arr[arr.length - 1]?.enabled ?? f.enabled) })
                  })}>Add switch</Button>
                </div>
              )
            })}
          </Card>

          {transient && (
            <Card title={`Last transient · ${transient.label}`} actions={staleT ? <span className="text-xs text-warn">Out of date</span> : undefined}>
              {transient.result.status === 'converged' ? (
                <div className="grid grid-cols-4 gap-3 text-xs">
                  <Stat label="Steps" value={transient.result.solver.steps.toLocaleString()} />
                  <Stat label="Fastest τ" value={fmtDuration(transient.result.solver.fastest_time_constant_s)} />
                  <Stat label="Max Picard" value={String(transient.result.solver.max_picard_iterations)} />
                  <Stat label="Solve time" value={`${(transient.result.elapsed_s * 1000).toFixed(0)} ms`} />
                </div>
              ) : <IssueList issues={transient.result.issues} />}
              {transient.result.status === 'converged' && <div className="flex justify-end"><Button size="sm" onClick={() => setMode('analyze')}>View response <Icon.Chevron size={12} /></Button></div>}
            </Card>
          )}
        </div>
      </div>
    </div>
  )
}

function Stat({ label, value }: { label: string; value: string }) {
  return <div><div className="text-fg-muted">{label}</div><div className="tabular-nums text-sm text-fg">{value}</div></div>
}
