import type { SteadyResult } from '../types/results'

// Sequential thermal colour scale (see DESIGN.md › Thermal scale).
const STOPS = ['#2b4c9b', '#2f86c9', '#3fb8a8', '#a8d05a', '#f2c14e', '#ef7d3c', '#d9342b']

function hexToRgb(h: string): [number, number, number] {
  const n = parseInt(h.slice(1), 16)
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255]
}
const RGB = STOPS.map(hexToRgb)

export function thermalColor(t: number): string {
  const x = Math.min(1, Math.max(0, Number.isFinite(t) ? t : 0)) * (RGB.length - 1)
  const i = Math.min(RGB.length - 2, Math.floor(x))
  const f = x - i
  const c = RGB[i].map((v, k) => Math.round(v + (RGB[i + 1][k] - v) * f))
  return `rgb(${c[0]},${c[1]},${c[2]})`
}

/** Text colour with sufficient contrast over a thermal fill. */
export function thermalInk(t: number): string {
  const [r, g, b] = (thermalColor(t).match(/\d+/g) ?? ['0', '0', '0']).map(Number)
  const lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255
  return lum > 0.5 ? '#0d0f12' : '#ffffff'
}

export const THERMAL_STOPS = STOPS

export function niceTicks(lo: number, hi: number, n = 5): number[] {
  const span = hi - lo
  if (!(span > 0)) return [lo]
  const raw = span / n
  const mag = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= n) ?? 10 * mag
  const out: number[] = []
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(Number(v.toFixed(10)))
  return out
}

/**
 * Colour-scale range shared by every canvas view: ambient, component bodies and the
 * inner and outer surface of each enclosure face, and heat-sink bases (so 2D and 3D legends always agree).
 */
export function thermalRange(r: SteadyResult | null): { lo: number; hi: number } | null {
  if (!r || r.status !== 'converged' || !r.components.length) return null
  const ts = [
    ...r.components.map((c) => c.case_temperature_k),
    ...r.nodes.filter((n) => /^wall:\w+:(in|out)$/.test(n.id)).map((n) => n.temperature_k),
    ...(r.heat_sinks ?? []).map((h) => h.base_temperature_k),
  ]
  const lo = Math.min(...ts, r.summary.ambient_temperature_k)
  let hi = Math.max(...ts)
  if (hi - lo < 1) hi = lo + 1
  return { lo, hi }
}
