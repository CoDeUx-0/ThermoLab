import { useEffect, useMemo, useState } from 'react'
import { C0, degC, fmt } from '../lib/units'
import { transientFootprints, transientStats, type SpatialResult, type SpatialSlice } from '../types/results'
import { LineChart } from './charts'
import { FieldMap, timeUnit } from './SpatialField'
import { Button, Icon, Segmented } from './ui'

const SLICE_OPTS: { value: SpatialSlice['id']; label: string; title: string }[] = [
  { value: 'top', label: 'Top', title: 'Top cell layer (seen from above)' },
  { value: 'mid', label: 'Mid', title: 'Mid-height cell layer' },
  { value: 'bottom', label: 'Bottom', title: 'Bottom cell layer (seen from above)' },
  { value: 'xz', label: 'x–z', title: 'Vertical section through the peak hot spot, along x' },
  { value: 'yz', label: 'y–z', title: 'Vertical section through the peak hot spot, along y' },
]

/** Transient 3D block field: slice switcher, time player, history chart and peak statistics. Every number
 * comes from the stored result (frames, series, stats); the colour range is common to all frames and slices. */
export function TransientBlockView({ f }: { f: SpatialResult }) {
  const frames = f.frames ?? []
  const s = transientStats(f)
  const tu = timeUnit(f.time?.duration_s ?? frames[frames.length - 1]?.time_s ?? 1)
  const tfmt = (t: number) => `${fmt(t / tu.k, tu.digits)} ${tu.unit}`
  const peakIdx = Math.max(0, frames.findIndex((x) => x.time_s === s.peak_time_s))
  const [idx, setIdx] = useState(peakIdx)
  const [playing, setPlaying] = useState(false)
  const [sid, setSid] = useState<SpatialSlice['id']>('top')
  useEffect(() => { setIdx(peakIdx); setPlaying(false) }, [f, peakIdx])
  useEffect(() => {
    if (!playing) return
    const id = window.setInterval(() => setIdx((i) => {
      if (i >= frames.length - 1) { setPlaying(false); return i }
      return i + 1
    }), 200)
    return () => window.clearInterval(id)
  }, [playing, frames.length])
  const fr = frames[Math.min(idx, frames.length - 1)]
  const meta = f.slices?.find((x) => x.id === sid) ?? f.slices?.[0]
  const lo = Math.min(...(f.series?.min_k ?? [s.min_k])), hi = Math.max(...(f.series?.max_k ?? [s.max_k]))
  const grid = fr?.slices?.[sid] ?? null
  const view = useMemo<SpatialResult | null>(() => {
    if (!meta || !grid) return null
    let best = -Infinity, bi = 0, bj = 0, removed = 0
    grid.forEach((row, j) => row.forEach((v, i) => {
      if (v === null) removed++ // cut-out cell
      else if (v > best) { best = v; bi = i; bj = j }
    }))
    const fps = meta.face ? transientFootprints(f).flatMap((p) => ((p as unknown as { faces?: { face: string; rect_m: [number, number, number, number] }[] }).faces ?? [])
      .filter((x) => x.face === meta.face).map((x) => ({ ...p, rect_m: x.rect_m }))) : []
    return { ...f, ...meta, temperature_k: grid, removed_cells: removed, footprints: fps as unknown as SpatialResult['footprints'],
      stats: { ...f.stats, min_k: lo, max_k: hi, hotspot_m: [meta.origin_m[0] + meta.x_m[bi], meta.origin_m[1] + meta.y_m[bj]] } }
  }, [f, meta, grid, lo, hi])
  if (!fr || !view || !meta || !grid) return <p className="text-xs text-fg-muted">No frames in this result.</p>
  const times = f.times_s ?? []
  const nearest = (t: number) => frames.reduce((b, x, k) => (Math.abs(x.time_s - t) < Math.abs(frames[b].time_s - t) ? k : b), 0)
  const solid = (g: (number | null)[][]) => g.flat().filter((v): v is number => v !== null) // cut-out cells are null
  const frMax = Math.max(...Object.values(fr.slices ?? {}).flatMap(solid))
  const sliceMax = Math.max(...solid(grid))
  const h = s.hotspot_3d_m
  const die = f.heated_layer
  const items: [string, string][] = [
    ['Peak max', `${degC(s.max_k)} °C at ${tfmt(s.peak_time_s)}`],
    ['Hot spot at peak', h ? `x ${fmt(h[0] * 1e3, 1)}, y ${fmt(h[1] * 1e3, 1)}, z ${fmt(h[2] * 1e3, 1)} mm` : '—'],
    ['Lumped at peak', `${degC(s.lumped_temperature_k)} °C (block mean ${s.mean_k - s.lumped_temperature_k >= 0 ? '+' : ''}${fmt(s.mean_k - s.lumped_temperature_k, 2)} K)`],
    ['Final max / mean', `${degC(s.final_max_k)} / ${degC(s.final_mean_k)} °C`],
    ['Largest mean − lumped', `${s.max_mean_minus_lumped_k >= 0 ? '+' : ''}${fmt(s.max_mean_minus_lumped_k, 2)} K at ${tfmt(s.max_deviation_time_s)}`],
  ]
  if (die) {
    items.push([`${die.name} peak`, `${degC(die.max_k)} °C at ${tfmt(die.peak_time_s ?? s.peak_time_s)}`])
    if (die.lumped_junction_k != null) {
      items.push(['Lumped junction peak', `${degC(die.lumped_junction_k)} °C at ${tfmt(die.lumped_junction_peak_time_s ?? s.peak_time_s)} (case + P·R_jc)`])
      items.push([`${die.name} − junction`, `${die.max_k - die.lumped_junction_k >= 0 ? '+' : ''}${fmt(die.max_k - die.lumped_junction_k, 2)} K at the peaks`])
    }
  }
  items.push(
    ['Time steps', `${f.time!.field_steps} × ${fmt(f.time!.field_step_s, f.time!.field_step_s < 1 ? 2 : 0)} s${f.time!.field_step_s > f.time!.lumped_step_s ? ` (lumped ${fmt(f.time!.lumped_step_s, f.time!.lumped_step_s < 1 ? 2 : 0)} s)` : ''}`],
    ['Energy balance', `${s.energy_balance_error.toExponential(1)} rel. (worst step)`],
  )
  if (f.elapsed_s != null) items.push(['Solve time', `${fmt(f.elapsed_s, 1)} s`])
  const series = [
    { label: 'Block max', values: (f.series?.max_k ?? []).map((v) => v - C0), color: 'var(--color-danger)' },
    { label: 'Block mean', values: (f.series?.mean_k ?? []).map((v) => v - C0), color: 'var(--color-accent)' },
    { label: 'Lumped node', values: (f.series?.lumped_k ?? []).map((v) => v - C0), color: 'var(--color-fg-muted)', dashed: true },
  ]
  if (f.series?.heated_max_k) series.push({ label: `${die?.name ?? 'Heated layer'} max`, values: f.series.heated_max_k.map((v) => v - C0), color: 'var(--color-warn)' })
  if (f.series?.junction_k) series.push({ label: 'Lumped junction', values: f.series.junction_k.map((v) => v - C0), color: 'var(--color-info)', dashed: true })
  return (
    <div>
      <div className="mb-1.5 flex flex-wrap items-center gap-2">
        <Segmented ariaLabel="Slice of the 3D field" size="sm" value={sid} onChange={setSid} options={SLICE_OPTS} />
        <span className="min-w-0 text-[11px] text-fg-muted">{meta.label}</span>
      </div>
      <div className="mb-1.5 flex flex-wrap items-center gap-2">
        <Button size="sm" icon={playing ? <Icon.Pause size={11} /> : <Icon.Play size={11} />}
          onClick={() => { if (!playing && idx >= frames.length - 1) setIdx(0); setPlaying(!playing) }}
          title={playing ? 'Pause' : 'Play the field over time'}>{playing ? 'Pause' : 'Play'}</Button>
        <input type="range" min={0} max={frames.length - 1} step={1} value={idx} aria-label="Time"
          aria-valuetext={`t = ${tfmt(fr.time_s)}, block max ${degC(frMax)} °C`}
          onChange={(e) => { setPlaying(false); setIdx(Number(e.target.value)) }}
          className="h-1.5 min-w-[120px] flex-1 cursor-pointer accent-[var(--color-accent)]" />
        <span className="w-[170px] text-right text-[11px] tabular-nums text-fg"><b className="font-medium">t = {tfmt(fr.time_s)}</b><span className="text-fg-muted"> · slice max {degC(sliceMax)} °C</span></span>
        <Button size="sm" variant="ghost" onClick={() => { setPlaying(false); setIdx(peakIdx) }} disabled={idx === peakIdx} title="Show the time of the peak temperature">Peak</Button>
      </div>
      <FieldMap f={view} />
      <p className="mt-0.5 text-[11px] text-fg-subtle">{frames.length} stored frames · sections pass through the hot spot at the peak · one colour range for all times and slices ({degC(lo)}–{degC(hi)} °C) · the ring marks the hottest cell of this slice at this time.</p>
      <div className="mt-3">
        <LineChart x={times.map((t) => t / tu.k)} xLabel="Time" xUnit={tu.unit} yLabel="Temperature" yUnit="°C" height={200}
          xFormat={(v) => fmt(v, Number.isInteger(Math.round(v * 1e6) / 1e6) ? 0 : 1)} cursorX={fr.time_s / tu.k} onPick={(i) => { setPlaying(false); setIdx(nearest(times[i])) }}
          series={series} />
        <p className="mt-0.5 text-[11px] text-fg-subtle">Click the chart to show that time on the map.</p>
      </div>
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1 text-xs @xl:grid-cols-3">
        {items.map(([k, v]) => <div key={k} className="min-w-0"><dt className="text-fg-muted">{k}</dt><dd className="truncate tabular-nums text-fg" title={v}>{v}</dd></div>)}
      </dl>
      {f.footprints.length > 0 && (
        <table className="mt-3 w-full text-xs tabular-nums">
          <thead className="text-fg-muted"><tr>{['Footprint', 'Peak max', 'at', 'Peak mean', 'At this time'].map((c, i) => <th key={c} className={`border-b border-line px-2 py-1 font-medium ${i ? 'text-right' : 'text-left'}`}>{c}</th>)}</tr></thead>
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
