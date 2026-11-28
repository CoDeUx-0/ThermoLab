import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api/client'
import { fieldDataUrl, isolines } from '../lib/field'
import { niceTicks, thermalColor } from '../lib/thermal'
import { C0, U, degC, fmt, fmtSig } from '../lib/units'
import { useStale, useWS } from '../store/workspace'
import type { CouplingMode, SpatialResult, SpatialTarget } from '../types/results'
import { ChartFrame, useWidth } from './charts'
import { Button, Icon, NumberField, Segmented, Select, Spinner, StatusChip, Toggle } from './ui'

const GRIDS = [
  { value: '50', label: 'Coarse', title: '50 cells on the long side' },
  { value: '100', label: 'Standard', title: '100 cells on the long side' },
  { value: '200', label: 'Fine', title: '200 cells on the long side' },
] as const
type GridKey = (typeof GRIDS)[number]['value']

export function SpatialPanel() {
  const project = useWS((s) => s.project)!
  const steady = useWS((s) => s.steady)
  const spatial = useWS((s) => s.spatial)
  const runSpatial = useWS((s) => s.runSpatial)
  const busy = useWS((s) => s.spatialRunning)
  const error = useWS((s) => s.spatialError)
  const serverHash = useWS((s) => s.serverHash)
  const runSteady = useWS((s) => s.run)
  const runningSteady = useWS((s) => s.running)
  const fieldOverlay = useWS((s) => s.fieldOverlay)
  const setFieldOverlay = useWS((s) => s.setFieldOverlay)
  const steadyStale = useStale('steady')
  const fieldStale = useStale('spatial')

  const [targets, setTargets] = useState<SpatialTarget[] | null>(null)
  const [targetsError, setTargetsError] = useState<string | null>(null)
  const [target, setTarget] = useState<string>(spatial?.request?.target ?? '')
  const [grid, setGrid] = useState<GridKey>((String(spatial?.request?.cells_long ?? 100) as GridKey))
  const [kOverride, setKOverride] = useState<number | null>(spatial?.request?.k_inplane_w_mk ?? null)
  const [coupling, setCoupling] = useState<CouplingMode>(spatial?.request?.coupling ?? 'one_way')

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

  const steadyOk = steady?.result.status === 'converged'
  const blockReason = !steadyOk ? 'Needs a converged steady-state run.' : steadyStale ? 'The steady results are out of date with the current inputs.' : null
  const f = spatial?.result.status === 'converged' ? spatial.result : null
  const tgt = targets?.find((t) => t.ref === target)
  const materialK = useMemo(() => {
    if (!tgt) return null
    const [kind, id] = tgt.ref.split(':')
    const matId = kind === 'component' ? project.components.find((c) => c.id === id)?.material_id : project.heat_sinks.find((h) => h.id === id)?.material_id
    const lib = useWS.getState().library.concat(project.custom_materials ?? [])
    return lib.find((m) => m.id === matId) ?? null
  }, [tgt, project])

  const canCouple = tgt?.kind === 'component'
  const mode: CouplingMode = canCouple ? coupling : 'one_way'
  const controls = (
    <div className="space-y-2">
      <div className="grid grid-cols-1 gap-2 @lg:grid-cols-[minmax(0,1fr)_auto_auto] @lg:items-end">
        <Select label="Part" value={target} disabled={!targets?.length || busy}
          options={(targets ?? []).map((t) => ({ value: t.ref, label: `${t.name} · ${fmt(t.thickness_m * 1e3, 2)} mm`, group: t.kind === 'component' ? 'Plate-like components' : 'Heat-sink bases' }))} onChange={setTarget} />
        <div className="min-w-0">
          <div className="mb-1 text-xs text-fg-muted">Grid</div>
          <Segmented ariaLabel="Grid resolution" size="sm" value={grid} onChange={setGrid} options={GRIDS.map((g) => ({ ...g }))} />
        </div>
        <div className="min-w-0">
          <div className="mb-1 text-xs text-fg-muted">Coupling</div>
          {canCouple ? (
            <Segmented ariaLabel="Coupling with the network model" size="sm" value={coupling} onChange={setCoupling}
              options={[{ value: 'one_way', label: 'One-way', title: 'Field only; the network results are not changed' },
                { value: 'two_way', label: 'Two-way', title: 'Feed the resolved spreading back into the network and iterate' }]} />
          ) : <div className="flex h-7 items-center text-xs text-fg-subtle" title="A heat-sink base already carries a spreading resistance in the network">One-way only</div>}
        </div>
      </div>
      <div className="grid grid-cols-1 gap-2 @lg:grid-cols-[minmax(0,1fr)_auto] @lg:items-end">
        <NumberField label="In-plane k" unit={U.kWmK} value={kOverride} allowEmpty min={0} minExclusive digits={4}
          placeholder={materialK ? `material ${fmtSig(materialK.conductivity_w_mk, 3)}` : 'material value'}
          onCommit={setKOverride} disabled={busy} />
        <Button variant="primary" icon={<Icon.Play size={12} />} loading={busy} disabled={!!blockReason || !target || busy}
          title={blockReason ?? 'Solve the 2D temperature field of the selected part'} onClick={() => runSpatial({ target, cells_long: Number(grid), k_inplane_w_mk: kOverride, coupling: mode })}>
          {mode === 'two_way' ? 'Solve coupled' : 'Solve field'}
        </Button>
      </div>
    </div>
  )

  return (
    <ChartFrame title="Spatial field · 2D finite volume"
      subtitle="In-plane temperature of one plate-like part, driven by the current steady run (sub-model)"
      table={f ? { headers: ['Footprint', 'Coupling', 'Heat in (W)', 'Mean (°C)', 'Max (°C)', 'Rise vs plate mean (K)', 'Spreading R (K/W)', 'Lumped spreading R (K/W)'],
        rows: f.footprints.map((p) => [p.name, p.coupling === 'heat_flow' ? 'imposed heat flow' : 'lumped temperature', fmt(p.heat_in_w, 3), degC(p.mean_temperature_k, 2), degC(p.max_temperature_k, 2),
          fmt(p.rise_above_plate_mean_k, 2), fmtSig(p.spreading_resistance_k_w, 3), fmtSig(p.lumped_spreading_k_w, 3)]) } : undefined}>
      <div className="@container space-y-3">
        {controls}
        {kOverride === null && tgt?.kind === 'component' && (
          <p className="text-[11px] leading-snug text-fg-subtle">Boards: in-plane k is set by copper (roughly 15–60 W/m·K for multilayer boards with planes); leave empty to use the material value.</p>
        )}
        {mode === 'two_way' && (
          <p className="text-[11px] leading-snug text-fg-subtle">Two-way adds the resolved spreading resistance under each heat-feeding part to its connection and re-solves the network until the heat flows settle (typically 3–5 rounds). The stored steady run is not changed.</p>
        )}
        {targetsError && <p className="text-xs text-danger" role="alert">{targetsError}</p>}
        {targets && !targets.length && <p className="text-xs text-fg-muted">No plate-like part in this design. Boards, plates (thickness ≤ 25 % of the smaller side) and heat-sink bases can be modelled.</p>}
        {blockReason && (
          <div className="flex flex-wrap items-center gap-2 rounded-xs border border-line bg-panel-2 px-2.5 py-1.5 text-xs text-warn">
            <Icon.Warn size={12} /><span className="min-w-0 flex-1">{blockReason} The field takes its boundary conditions from it.</span>
            <Button icon={<Icon.Play size={11} />} loading={runningSteady === 'steady'} disabled={!!runningSteady} onClick={() => runSteady('steady')}>Run steady</Button>
          </div>
        )}
        {error && <p className="rounded-xs border border-danger/40 px-2.5 py-1.5 text-xs text-danger" role="alert">{error}</p>}
        {busy && !f && <div className="flex h-40 items-center justify-center gap-2 text-xs text-fg-muted"><Spinner />Solving the field…</div>}
        {!f && !busy && !error && !blockReason && (
          <p className="text-xs text-fg-muted">Solves steady 2D conduction across the part on a finite-volume grid, using the heat flows, temperatures and surface coefficients of the current steady run as boundary conditions. Shows hot spots under components and the spreading resistance the lumped model leaves out.</p>
        )}
        {f && (
          <div className={busy ? 'pointer-events-none opacity-60 transition-opacity' : ''} aria-busy={busy}>
            {fieldStale && (
              <div className="mb-2 flex items-center gap-1.5 text-xs text-warn"><Icon.Warn size={12} />Field is from an earlier steady run or inputs: solve again to update. It is hidden on the canvas.</div>
            )}
            <div className="mb-2 flex flex-wrap items-baseline gap-x-3 gap-y-0.5 text-xs">
              <span className="font-medium text-fg">{f.name}</span>
              <span className="tabular-nums text-fg-muted">{f.cells[0]} × {f.cells[1]} cells · {fmt(f.size_m[0] * 1e3, 1)} × {fmt(f.size_m[1] * 1e3, 1)} × {fmt(f.thickness_m * 1e3, 2)} mm</span>
              <GridBadge f={f} />
              {f.target.startsWith('component:') && f.plane_axes.join('') === 'xy' && (
                <span className="ml-auto"><Toggle label="Show on canvas" checked={fieldOverlay} onChange={setFieldOverlay} disabled={fieldStale} /></span>
              )}
            </div>
            <FieldMap f={f} />
            {f.coupling?.mode === 'two_way' && <CoupledTemps f={f} />}
            <FieldStats f={f} />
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
        <thead className="text-fg-muted"><tr>{['Component', 'Network', 'Coupled', 'Δ', 'Status'].map((h, i) => <th key={h} className={`border-b border-line px-2 py-1 font-medium ${i ? 'text-right' : 'text-left'}`}>{h}</th>)}</tr></thead>
        <tbody>
          {comps.map((x) => (
            <tr key={x.id} className="hover:bg-panel">
              <td className="border-b border-line px-2 py-1"><button className="rounded-xs text-left text-fg hover:underline" onClick={() => select({ type: 'component', id: x.id })}>{x.name}</button><span className="ml-1 text-fg-subtle">{x.basis}</span></td>
              <td className="border-b border-line px-2 py-1 text-right">{degC(x.lumped_k)} °C</td>
              <td className="border-b border-line px-2 py-1 text-right font-medium text-fg">{degC(x.coupled_k)} °C</td>
              <td className={`border-b border-line px-2 py-1 text-right ${x.delta_k > 0.05 ? 'text-danger' : x.delta_k < -0.05 ? 'text-ok' : 'text-fg-muted'}`}>{x.delta_k > 0 ? '+' : ''}{fmt(x.delta_k, 1)} K</td>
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
    ['Hot spot', `${f.plane_axes[0]} ${fmt(s.hotspot_m[0] * 1e3, 1)}, ${f.plane_axes[1]} ${fmt(s.hotspot_m[1] * 1e3, 1)} mm`],
    ['Energy balance', `${s.energy_balance_error.toExponential(1)} rel.`],
  ]
  return (
    <>
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1 text-xs @xl:grid-cols-4">
        {items.map(([k, v]) => <div key={k} className="min-w-0"><dt className="text-fg-muted">{k}</dt><dd className="truncate tabular-nums text-fg" title={v}>{v}</dd></div>)}
      </dl>
      {f.footprints.length > 0 && (
        <table className="mt-3 w-full text-xs tabular-nums">
          <thead className="text-fg-muted"><tr>{['Footprint', 'Heat in', 'Mean', 'Max', 'Rise vs mean', 'Spreading R'].map((h, i) => <th key={h} className={`border-b border-line px-2 py-1 font-medium ${i ? 'text-right' : 'text-left'}`}>{h}</th>)}</tr></thead>
          <tbody>
            {f.footprints.map((p) => (
              <tr key={p.ref}>
                <td className="border-b border-line px-2 py-1 text-fg">{p.name}<span className="ml-1 text-fg-subtle" title={p.coupling === 'heat_flow' ? 'Lumped heat flow imposed over the footprint' : 'Held at the lumped temperature of this part'}>{p.coupling === 'heat_flow' ? 'flux' : 'temp.'}</span></td>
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
function FieldMap({ f }: { f: SpatialResult }) {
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
    if (e.key === 'Home') { // jump to the hot spot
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
        aria-label={`Temperature field of ${f.name}: ${degC(lo)} to ${degC(hi)} °C, hot spot at ${f.plane_axes[0]} ${fmt(hot[0] * 1e3, 1)} mm, ${f.plane_axes[1]} ${fmt(hot[1] * 1e3, 1)} mm. Focus and use the arrow keys to read temperatures; Home jumps to the hot spot.`}
        onPointerMove={onMove} onPointerLeave={() => setProbe(null)} onKeyDown={onKey} onBlur={() => setProbe(null)}>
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
        <g pointerEvents="none">
          <circle cx={sx(hot[0])} cy={sy(hot[1])} r={5} fill="none" strokeWidth={3} style={{ stroke: 'var(--color-bg)' }} />
          <circle cx={sx(hot[0])} cy={sy(hot[1])} r={5} fill="none" strokeWidth={1.25} style={{ stroke: 'var(--color-fg)' }} />
        </g>
        <rect x={ox} y={T} width={pw} height={ph} fill="none" style={{ stroke: 'var(--color-line-strong)' }} pointerEvents="none" />
        {probe && (
          <g pointerEvents="none">
            <line x1={ci(probe.i)} x2={ci(probe.i)} y1={T} y2={T + ph} strokeWidth={0.75} style={{ stroke: 'var(--color-fg)', strokeOpacity: 0.5 }} />
            <line x1={ox} x2={ox + pw} y1={cj(probe.j)} y2={cj(probe.j)} strokeWidth={0.75} style={{ stroke: 'var(--color-fg)', strokeOpacity: 0.5 }} />
            <circle cx={ci(probe.i)} cy={cj(probe.j)} r={3} strokeWidth={1.25} style={{ fill: thermalColor((probeT! - lo) / (hi - lo)), stroke: 'var(--color-fg)' }} />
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
          <span className="tabular-nums text-fg">{f.plane_axes[0]} {fmt(probeX * 1e3, 1)} mm · {f.plane_axes[1]} {fmt(probeY * 1e3, 1)} mm · <b className="font-medium">{degC(probeT, 2)} °C</b></span>
        ) : <span>Hover the map, or focus it and use the arrow keys, to read temperatures (Home: hot spot).</span>}
        <span className="ml-auto flex items-center gap-3 text-fg-subtle">
          <span className="flex items-center gap-1"><svg width="14" height="8" aria-hidden><line x1="0" y1="4" x2="14" y2="4" strokeWidth="1" strokeDasharray="4 3" style={{ stroke: 'var(--color-fg)' }} /></svg>footprint</span>
          <span className="flex items-center gap-1"><svg width="10" height="10" aria-hidden><circle cx="5" cy="5" r="3.5" fill="none" strokeWidth="1.25" style={{ stroke: 'var(--color-fg)' }} /></svg>hot spot</span>
          {levels.length > 1 && <span>isotherms every {fmt(levels[1] - levels[0], levels[1] - levels[0] < 1 ? 2 : 1)} K</span>}
        </span>
      </div>
    </div>
  )
}
