import { useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { niceTicks } from '../lib/thermal'
import { fmt } from '../lib/units'

export const SERIES_COLORS = ['#5b9bff', '#ef7d3c', '#45c08f', '#c98bff', '#f2c14e', '#3fc4d8', '#ff7aa8', '#a3aab6']

export function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null)
  const [w, setW] = useState(600)
  useLayoutEffect(() => {
    if (!ref.current) return
    const ro = new ResizeObserver(([e]) => setW(e.contentRect.width))
    ro.observe(ref.current)
    return () => ro.disconnect()
  }, [])
  return [ref, w] as const
}

export function ChartFrame({ title, subtitle, children, table, actions }: {
  title: string; subtitle?: string; children: ReactNode; table?: { headers: string[]; rows: (string | number)[][] }; actions?: ReactNode
}) {
  const [showTable, setShowTable] = useState(false)
  const id = useId()
  return (
    <figure className="rounded-sm border border-line bg-panel" aria-labelledby={id}>
      <figcaption className="flex items-start justify-between gap-3 border-b border-line px-3 py-2">
        <div>
          <div id={id} className="text-sm font-medium text-fg">{title}</div>
          {subtitle && <div className="text-xs text-fg-muted">{subtitle}</div>}
        </div>
        <div className="flex items-center gap-2">
          {actions}
          {table && (
            <button onClick={() => setShowTable(!showTable)} aria-pressed={showTable}
              className="h-6 rounded-xs border border-line-strong px-2 text-xs text-fg-muted hover:bg-panel-2 hover:text-fg">
              {showTable ? 'Chart' : 'Data'}
            </button>
          )}
        </div>
      </figcaption>
      <div className="p-3">
        {showTable && table ? (
          <div className="max-h-72 overflow-auto">
            <table className="w-full text-xs tabular-nums">
              <thead className="sticky top-0 bg-panel"><tr>{table.headers.map((h) => <th key={h} className="border-b border-line px-2 py-1 text-left font-medium text-fg-muted">{h}</th>)}</tr></thead>
              <tbody>{table.rows.map((r, i) => <tr key={i} className="hover:bg-panel-2">{r.map((c, j) => <td key={j} className="border-b border-line px-2 py-1">{c}</td>)}</tr>)}</tbody>
            </table>
          </div>
        ) : children}
      </div>
    </figure>
  )
}

// ---------------------------------------------------------------------------------------
// Horizontal bars with optional reference markers and comparison ghosts
// ---------------------------------------------------------------------------------------
export interface BarRow {
  label: string
  value: number
  secondary?: number | null // e.g. junction temperature (drawn as tick)
  compare?: number | null // baseline run value (ghost bar)
  limit?: number | null
  color?: string
  tone?: 'danger' | 'warn' | null
}

export function HBarChart({ rows, unit, baseline, xLabel, format = (v) => fmt(v, 1), legend }: {
  rows: BarRow[]; unit: string; baseline?: number; xLabel: string; format?: (v: number) => string; legend?: ReactNode
}) {
  const [ref, W] = useWidth<HTMLDivElement>()
  const LBL = Math.min(170, W * 0.32), RIGHT = 64, ROW = 26, TOP = 4
  const all = rows.flatMap((r) => [r.value, r.secondary ?? r.value, r.compare ?? r.value, r.limit ?? r.value])
  const lo = baseline ?? Math.min(0, ...all)
  let hi = Math.max(...all, lo + 1)
  hi = hi + (hi - lo) * 0.04
  const ticks = niceTicks(lo, hi, Math.max(3, Math.floor((W - LBL - RIGHT) / 80)))
  const x = (v: number) => LBL + ((v - lo) / (hi - lo)) * (W - LBL - RIGHT)
  const H = TOP + rows.length * ROW + 34
  const [hover, setHover] = useState<number | null>(null)
  return (
    <div ref={ref}>
      <svg width={W} height={H} role="img" aria-label={`${xLabel} by item`}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={x(t)} y1={TOP} x2={x(t)} y2={TOP + rows.length * ROW} stroke="#262b33" />
            <text x={x(t)} y={TOP + rows.length * ROW + 14} textAnchor="middle" fontSize={10} fill="#a3aab6">{fmt(t, Math.abs(t) < 10 && t % 1 ? 1 : 0)}</text>
          </g>
        ))}
        <text x={(LBL + W - RIGHT) / 2} y={H - 3} textAnchor="middle" fontSize={11} fill="#a3aab6">{xLabel} ({unit})</text>
        {rows.map((r, i) => {
          const y = TOP + i * ROW
          const col = r.tone === 'danger' ? '#f06464' : r.tone === 'warn' ? '#e8a640' : r.color ?? '#5b9bff'
          return (
            <g key={r.label + i} onPointerEnter={() => setHover(i)} onPointerLeave={() => setHover(null)}>
              <rect x={0} y={y} width={W} height={ROW} fill={hover === i ? '#1a1e24' : 'transparent'} />
              <text x={LBL - 8} y={y + ROW / 2} textAnchor="end" dominantBaseline="middle" fontSize={12} fill="#e7e9ed">{r.label.length > 24 ? r.label.slice(0, 23) + '…' : r.label}</text>
              {r.compare != null && <rect x={x(lo)} y={y + 5} width={Math.max(0, x(r.compare) - x(lo))} height={ROW - 10} fill="none" stroke="#858d9b" strokeDasharray="2 2" />}
              <rect x={x(lo)} y={y + 8} width={Math.max(1, x(r.value) - x(lo))} height={ROW - 16} fill={col} rx={1} />
              {r.secondary != null && <line x1={x(r.secondary)} x2={x(r.secondary)} y1={y + 4} y2={y + ROW - 4} stroke="#e7e9ed" strokeWidth={2} />}
              {r.limit != null && (
                <g>
                  <line x1={x(r.limit)} x2={x(r.limit)} y1={y + 2} y2={y + ROW - 2} stroke="#f06464" strokeWidth={1.5} />
                  <path d={`M${x(r.limit) - 3} ${y + 2} h6 l-3 4z`} fill="#f06464" />
                </g>
              )}
              <text x={W - RIGHT + 6} y={y + ROW / 2} dominantBaseline="middle" fontSize={12} fill="#e7e9ed">
                {format(r.secondary ?? r.value)}
              </text>
              {hover === i && (
                <title>{`${r.label}: ${format(r.value)} ${unit}${r.secondary != null ? ` · secondary ${format(r.secondary)}` : ''}${r.compare != null ? ` · baseline ${format(r.compare)}` : ''}${r.limit != null ? ` · limit ${format(r.limit)}` : ''}`}</title>
              )}
            </g>
          )
        })}
        {baseline !== undefined && <line x1={x(baseline)} x2={x(baseline)} y1={TOP} y2={TOP + rows.length * ROW} stroke="#a3aab6" />}
      </svg>
      {legend && <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-fg-muted">{legend}</div>}
    </div>
  )
}

export function LegendItem({ swatch, label }: { swatch: ReactNode; label: string }) {
  return <span className="flex items-center gap-1.5">{swatch}{label}</span>
}

// ---------------------------------------------------------------------------------------
// Line chart (shared x)
// ---------------------------------------------------------------------------------------
export interface LineSeries {
  label: string; values: number[]; color?: string; dashed?: boolean
  /** draw on top of series with a lower `z` (default 0); legend and tooltip keep the given order */
  z?: number
  /** outline the line in the panel colour so it stays legible where it overlaps another series */
  halo?: boolean
}

export function LineChart({ x, series, xLabel, yLabel, xUnit, yUnit, logY, height = 240, xFormat = (v) => fmt(v, 0), yFormat = (v) => fmt(v, 1), hLines = [], cursorX, onPick }: {
  x: number[]; series: LineSeries[]; xLabel: string; yLabel: string; xUnit: string; yUnit: string; logY?: boolean; height?: number
  xFormat?: (v: number) => string; yFormat?: (v: number) => string; hLines?: { y: number; label: string; color: string }[]
  /** x of a persistent cursor (e.g. the time shown elsewhere) */
  cursorX?: number
  /** click: index of the nearest x */
  onPick?: (i: number) => void
}) {
  const [ref, W] = useWidth<HTMLDivElement>()
  const L = 52, R = 14, T = 10, B = 38
  const [hi, setHi] = useState<number | null>(null)
  const tf = (v: number) => (logY ? Math.log10(Math.max(v, 1e-300)) : v)
  const vals = series.flatMap((s) => s.values).filter((v) => Number.isFinite(v) && (!logY || v > 0)).map(tf)
  hLines.forEach((h) => vals.push(tf(h.y)))
  let y0 = Math.min(...vals), y1 = Math.max(...vals)
  if (!(y1 > y0)) { y0 -= 1; y1 += 1 }
  const pad = (y1 - y0) * 0.06
  y0 -= pad; y1 += pad
  const x0 = x[0] ?? 0, x1 = x[x.length - 1] ?? 1
  const sx = (v: number) => L + ((v - x0) / (x1 - x0 || 1)) * (W - L - R)
  const sy = (v: number) => T + (1 - (tf(v) - y0) / (y1 - y0)) * (height - T - B)
  const xt = niceTicks(x0, x1, Math.max(3, Math.floor((W - L - R) / 90)))
  const yt = logY ? Array.from({ length: Math.floor(y1) - Math.ceil(y0) + 1 }, (_, i) => 10 ** (Math.ceil(y0) + i)) : niceTicks(y0, y1, 5)

  const onMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    const px = e.clientX - r.left
    const xv = x0 + ((px - L) / (W - L - R)) * (x1 - x0)
    let best = 0
    for (let i = 1; i < x.length; i++) if (Math.abs(x[i] - xv) < Math.abs(x[best] - xv)) best = i
    setHi(best)
  }

  return (
    <div ref={ref} className="relative">
      <svg width={W} height={height} onPointerMove={onMove} onPointerLeave={() => setHi(null)} role="img" aria-label={`${yLabel} versus ${xLabel}`}
        onClick={onPick ? () => { if (hi !== null) onPick(hi) } : undefined} style={onPick ? { cursor: 'pointer' } : undefined}>
        {yt.map((t) => (
          <g key={t}>
            <line x1={L} x2={W - R} y1={sy(t)} y2={sy(t)} stroke="#262b33" />
            <text x={L - 6} y={sy(t)} textAnchor="end" dominantBaseline="middle" fontSize={10} fill="#a3aab6">{logY ? `1e${Math.round(Math.log10(t))}` : yFormat(t)}</text>
          </g>
        ))}
        {xt.map((t) => (
          <text key={t} x={sx(t)} y={height - B + 14} textAnchor="middle" fontSize={10} fill="#a3aab6">{xFormat(t)}</text>
        ))}
        <line x1={L} x2={W - R} y1={height - B} y2={height - B} stroke="#363c47" />
        <line x1={L} x2={L} y1={T} y2={height - B} stroke="#363c47" />
        <text x={(L + W - R) / 2} y={height - 6} textAnchor="middle" fontSize={11} fill="#a3aab6">{xLabel} ({xUnit})</text>
        <text x={12} y={(T + height - B) / 2} textAnchor="middle" fontSize={11} fill="#a3aab6" transform={`rotate(-90 12 ${(T + height - B) / 2})`}>{yLabel} ({yUnit})</text>
        {hLines.map((h) => (
          <g key={h.label}>
            <line x1={L} x2={W - R} y1={sy(h.y)} y2={sy(h.y)} stroke={h.color} strokeDasharray="4 3" />
            <text x={W - R - 2} y={sy(h.y) - 4} textAnchor="end" fontSize={10} fill={h.color}>{h.label}</text>
          </g>
        ))}
        {series.map((s, i) => ({ s, i })).sort((a, b) => (a.s.z ?? 0) - (b.s.z ?? 0)).map(({ s, i }) => {
          const pts = s.values.map((v, k) => (Number.isFinite(v) && (!logY || v > 0) ? `${sx(x[k]).toFixed(1)},${sy(v).toFixed(1)}` : null)).filter(Boolean).join(' ')
          const dash = s.dashed ? '4 3' : undefined
          return (
            <g key={s.label}>
              {s.halo && <polyline fill="none" style={{ stroke: 'var(--color-panel)' }} strokeWidth={4} strokeLinecap="butt" strokeDasharray={dash} points={pts} />}
              <polyline fill="none" style={{ stroke: s.color ?? SERIES_COLORS[i % SERIES_COLORS.length] }} strokeWidth={1.6} strokeDasharray={dash} points={pts} />
            </g>
          )
        })}
        {cursorX !== undefined && (
          <line x1={sx(cursorX)} x2={sx(cursorX)} y1={T} y2={height - B} strokeWidth={1.25} pointerEvents="none" style={{ stroke: 'var(--color-accent)' }} />
        )}
        {hi !== null && (
          <g pointerEvents="none">
            <line x1={sx(x[hi])} x2={sx(x[hi])} y1={T} y2={height - B} stroke="#5b6170" />
            {series.map((s, i) => Number.isFinite(s.values[hi]) && (!logY || s.values[hi] > 0) && (
              <circle key={s.label} cx={sx(x[hi])} cy={sy(s.values[hi])} r={3} style={{ fill: s.color ?? SERIES_COLORS[i % SERIES_COLORS.length] }} />
            ))}
          </g>
        )}
      </svg>
      {hi !== null && (
        <div className="pointer-events-none absolute top-2 rounded-sm border border-line bg-raised px-2 py-1.5 text-xs shadow-lg"
          style={{ left: Math.min(sx(x[hi]) + 10, W - 190) }}>
          <div className="mb-1 text-fg-muted">{xLabel} {xFormat(x[hi])} {xUnit}</div>
          {series.map((s, i) => (
            <div key={s.label} className="flex items-center gap-2 tabular-nums">
              <span className="h-0.5 w-3" style={{ background: s.color ?? SERIES_COLORS[i % SERIES_COLORS.length] }} />
              <span className="text-fg-muted">{s.label}</span>
              <span className="ml-auto pl-3 text-fg">{logY ? s.values[hi]?.toExponential(2) : yFormat(s.values[hi])}</span>
            </div>
          ))}
        </div>
      )}
      <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-fg-muted">
        {series.map((s, i) => (
          <span key={s.label} className="flex items-center gap-1.5">
            <svg width="14" height="4" aria-hidden><line x1="0" y1="2" x2="14" y2="2" style={{ stroke: s.color ?? SERIES_COLORS[i % SERIES_COLORS.length] }} strokeWidth="2" strokeDasharray={s.dashed ? '3 2' : undefined} /></svg>
            {s.label}
          </span>
        ))}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------------------
// XY chart: independent x per series (fan / system curves), point markers, shaded x band
// Colours are design tokens (CSS variables) so the chart follows the theme.
// ---------------------------------------------------------------------------------------
export interface XYSeries { label: string; points: [number, number][]; color: string; dashed?: boolean }
export interface XYMarker { x: number; y: number; label: string; color: string }

export function XYChart({ series, markers = [], band, xLabel, yLabel, xUnit, yUnit, height = 220, xFormat = (v) => fmt(v, 1), yFormat = (v) => fmt(v, 0), ariaLabel }: {
  series: XYSeries[]; markers?: XYMarker[]; band?: { x0: number; x1: number; label: string }
  xLabel: string; yLabel: string; xUnit: string; yUnit: string; height?: number
  xFormat?: (v: number) => string; yFormat?: (v: number) => string; ariaLabel: string
}) {
  const [ref, W] = useWidth<HTMLDivElement>()
  const L = 44, R = 12, T = 10, B = 34
  const xs = series.flatMap((s) => s.points.map((p) => p[0])).concat(markers.map((m) => m.x)).filter(Number.isFinite)
  const ys = series.flatMap((s) => s.points.map((p) => p[1])).concat(markers.map((m) => m.y)).filter(Number.isFinite)
  const x0 = 0, x1 = Math.max(...xs, 1e-9)
  const y0 = 0, y1 = Math.max(...ys, 1e-9) * 1.08
  const sx = (v: number) => L + ((v - x0) / (x1 - x0 || 1)) * (W - L - R)
  const sy = (v: number) => T + (1 - (Math.min(v, y1) - y0) / (y1 - y0 || 1)) * (height - T - B)
  const xt = niceTicks(x0, x1, Math.max(3, Math.floor((W - L - R) / 70)))
  const yt = niceTicks(y0, y1, 4)
  const muted = 'var(--color-fg-muted)'
  return (
    <div ref={ref}>
      <svg width={W} height={height} role="img" aria-label={ariaLabel}>
        {band && band.x1 > band.x0 && (
          <g>
            <rect x={sx(band.x0)} y={T} width={Math.max(0, sx(Math.min(band.x1, x1)) - sx(band.x0))} height={height - T - B}
              style={{ fill: 'var(--color-warn)', fillOpacity: 0.08 }} />
            <text x={sx(band.x0) + 4} y={T + 11} fontSize={10} style={{ fill: 'var(--color-warn)' }}>{band.label}</text>
          </g>
        )}
        {yt.map((t) => (
          <g key={t}>
            <line x1={L} x2={W - R} y1={sy(t)} y2={sy(t)} style={{ stroke: 'var(--color-line)' }} />
            <text x={L - 6} y={sy(t)} textAnchor="end" dominantBaseline="middle" fontSize={10} style={{ fill: muted }}>{yFormat(t)}</text>
          </g>
        ))}
        {xt.map((t) => <text key={t} x={sx(t)} y={height - B + 14} textAnchor="middle" fontSize={10} style={{ fill: muted }}>{xFormat(t)}</text>)}
        <line x1={L} x2={W - R} y1={height - B} y2={height - B} style={{ stroke: 'var(--color-line-strong)' }} />
        <line x1={L} x2={L} y1={T} y2={height - B} style={{ stroke: 'var(--color-line-strong)' }} />
        <text x={(L + W - R) / 2} y={height - 4} textAnchor="middle" fontSize={11} style={{ fill: muted }}>{xLabel} ({xUnit})</text>
        <text x={11} y={(T + height - B) / 2} textAnchor="middle" fontSize={11} style={{ fill: muted }} transform={`rotate(-90 11 ${(T + height - B) / 2})`}>{yLabel} ({yUnit})</text>
        {series.map((s) => (
          <polyline key={s.label} fill="none" strokeWidth={1.75} strokeDasharray={s.dashed ? '4 3' : undefined} style={{ stroke: s.color }}
            points={s.points.filter((p) => Number.isFinite(p[0]) && Number.isFinite(p[1]) && p[1] <= y1).map((p) => `${sx(p[0]).toFixed(1)},${sy(p[1]).toFixed(1)}`).join(' ')} />
        ))}
        {markers.map((m) => (
          <g key={m.label}>
            <line x1={sx(m.x)} x2={sx(m.x)} y1={sy(m.y)} y2={height - B} strokeDasharray="2 3" style={{ stroke: m.color }} />
            <circle cx={sx(m.x)} cy={sy(m.y)} r={4} style={{ fill: m.color, stroke: 'var(--color-bg)' }} strokeWidth={1.5} />
            <text x={Math.min(sx(m.x) + 7, W - R - 4)} y={sy(m.y) - 7} fontSize={10} textAnchor={sx(m.x) > W - 120 ? 'end' : 'start'}
              style={{ fill: 'var(--color-fg)', paintOrder: 'stroke', stroke: 'var(--color-panel)', strokeWidth: 3, strokeLinejoin: 'round' }}>{m.label}</text>
          </g>
        ))}
      </svg>
      <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-fg-muted">
        {series.map((s) => (
          <span key={s.label} className="flex items-center gap-1.5">
            <svg width="14" height="4" aria-hidden><line x1="0" y1="2" x2="14" y2="2" strokeWidth="2" strokeDasharray={s.dashed ? '3 2' : undefined} style={{ stroke: s.color }} /></svg>
            {s.label}
          </span>
        ))}
      </div>
    </div>
  )
}
