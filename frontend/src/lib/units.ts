// Display-unit conversions. The document is always SI; conversions happen only at the UI edge.

export const C0 = 273.15

export interface UnitDef {
  label: string
  toDisplay: (si: number) => number
  fromDisplay: (v: number) => number
}

const lin = (label: string, factor: number, offset = 0): UnitDef => ({
  label,
  toDisplay: (si) => si / factor - offset,
  fromDisplay: (v) => (v + offset) * factor,
})

export const U = {
  mm: lin('mm', 1e-3),
  m: lin('m', 1),
  mm2: lin('mm²', 1e-6),
  degC: { label: '°C', toDisplay: (k: number) => k - C0, fromDisplay: (c: number) => c + C0 } as UnitDef,
  K: lin('K', 1),
  W: lin('W', 1),
  KperW: lin('K/W', 1),
  m3h: lin('m³/h', 1 / 3600),
  hcoef: lin('W/m²K', 1),
  m2KW: lin('m²K/W', 1),
  ms: lin('m/s', 1),
  kPa: lin('kPa', 1e3),
  s: lin('s', 1),
  min: lin('min', 60),
  none: lin('', 1),
  kWmK: lin('W/m·K', 1),
  kgm3: lin('kg/m³', 1),
  JkgK: lin('J/kg·K', 1),
  MJm3K: lin('MJ/m³·K', 1e6),
  Pa: lin('Pa', 1),
  cfm: lin('CFM', 0.000471947),
  Kflow: lin('Pa·s²/m⁶', 1),
  pct: lin('%', 0.01),
}

export const CFM_M3S = 0.000471947

export function fmt(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  return v.toFixed(digits)
}

export function fmtSig(v: number | null | undefined, sig = 3): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  if (v === 0) return '0'
  const a = Math.abs(v)
  if (a >= 1e5 || a < 1e-3) return v.toExponential(sig - 1)
  return Number(v.toPrecision(sig)).toString()
}

export const degC = (k: number | null | undefined, digits = 1) => (k === null || k === undefined ? '—' : fmt(k - C0, digits))

export function fmtDuration(s: number | null): string {
  if (s === null || !Number.isFinite(s)) return '—'
  if (s < 120) return `${s.toFixed(0)} s`
  if (s < 7200) return `${(s / 60).toFixed(1)} min`
  return `${(s / 3600).toFixed(2)} h`
}

export function timeAgo(iso: string): string {
  const d = (Date.now() - new Date(iso).getTime()) / 1000
  if (d < 60) return 'just now'
  if (d < 3600) return `${Math.floor(d / 60)} min ago`
  if (d < 86400) return `${Math.floor(d / 3600)} h ago`
  return new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}
