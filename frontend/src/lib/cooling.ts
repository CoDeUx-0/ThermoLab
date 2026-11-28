// Geometry helpers for vents and plate-fin heat sinks. Mirrors backend engine/enclosure.py
// (vent_rect, sink_box) and engine/heatsink.py (FinArray). All values SI, cavity coordinates.
import type { FaceName, HeatSink, Project, Vent } from '../types/project'

export type Ax = 'x' | 'y' | 'z'
export const AXES: Ax[] = ['x', 'y', 'z']
export const FACE_NORMAL: Record<FaceName, Ax> = { left: 'x', right: 'x', front: 'y', back: 'y', bottom: 'z', top: 'z' }
export const FACE_HIGH: Record<FaceName, boolean> = { left: false, right: true, front: false, back: true, bottom: false, top: true }
/** In-plane axes of a face: [width axis, height axis] (matches the backend's _in_plane). */
export const IN_PLANE: Record<FaceName, [Ax, Ax]> = {
  left: ['y', 'z'], right: ['y', 'z'], front: ['x', 'z'], back: ['x', 'z'], bottom: ['x', 'y'], top: ['x', 'y'],
}

export interface Box { lo: Record<Ax, number>; hi: Record<Ax, number> }

export function cavity(p: Project): Record<Ax, number> {
  const t = p.enclosure.wall_thickness_m
  return { x: p.enclosure.size_m.x - 2 * t, y: p.enclosure.size_m.y - 2 * t, z: p.enclosure.size_m.z - 2 * t }
}

const v3 = (x: number, y: number, z: number): Record<Ax, number> => ({ x, y, z })

/** Opening as a slab through the wall. */
export function ventBox(v: Vent, p: Project): Box {
  const cav = cavity(p)
  const t = p.enclosure.wall_thickness_m
  const [u, w] = IN_PLANE[v.face]
  const n = FACE_NORMAL[v.face]
  const c = v.center_m ?? v3(cav.x / 2, cav.y / 2, cav.z / 2)
  const lo = v3(0, 0, 0), hi = v3(0, 0, 0)
  lo[u] = c[u] - v.width_m / 2; hi[u] = c[u] + v.width_m / 2
  lo[w] = c[w] - v.height_m / 2; hi[w] = c[w] + v.height_m / 2
  if (FACE_HIGH[v.face]) { lo[n] = cav[n]; hi[n] = cav[n] + t } else { lo[n] = -t; hi[n] = 0 }
  return { lo, hi }
}

export const ventEffectiveArea = (v: Vent) => v.width_m * v.height_m * v.free_area_ratio * v.discharge_coefficient

export interface FinGeometry {
  spacing: number
  corrected: number
  totalArea: number
  footprint: number
  solidVolume: number
  openFraction: number
  valid: boolean
}

export function finGeometry(hs: HeatSink): FinGeometry {
  const { length_m: L, width_m: W, fin_count: N, fin_height_m: H, fin_thickness_m: tf, base_thickness_m: tb } = hs
  const spacing = N > 1 ? (W - N * tf) / (N - 1) : NaN
  const corrected = H + tf / 2
  const totalArea = N * 2 * L * corrected + L * W - N * tf * L
  return {
    spacing, corrected, totalArea, footprint: L * W, solidVolume: L * W * tb + N * tf * H * L,
    openFraction: ((N - 1) * spacing) / W, valid: N >= 2 && spacing > 0 && L > 0 && W > 0 && H > 0 && tf > 0 && tb > 0,
  }
}

export function mountParts(hs: HeatSink): { kind: 'component' | 'wall'; ref: string } {
  const [kind, ref] = hs.mount.split(':')
  return { kind: kind === 'wall' ? 'wall' : 'component', ref: ref ?? '' }
}

/** Axis across the fins (width direction) and the outward (fin-height) direction. */
export function sinkAxes(hs: HeatSink): { along: Ax; across: Ax; up: Ax; upSign: 1 | -1 } | null {
  const m = mountParts(hs)
  if (m.kind === 'component') {
    if (hs.fin_direction === 'z') return null
    return { along: hs.fin_direction, across: hs.fin_direction === 'x' ? 'y' : 'x', up: 'z', upSign: 1 }
  }
  const f = m.ref as FaceName
  if (!(f in FACE_NORMAL)) return null
  const n = FACE_NORMAL[f]
  if (hs.fin_direction === n) return null
  const across = IN_PLANE[f].find((a) => a !== hs.fin_direction)!
  return { along: hs.fin_direction, across, up: n, upSign: FACE_HIGH[f] ? 1 : -1 }
}

/** Base plate and fins as boxes (cavity coordinates); wall-mounted sinks lie outside the walls. */
export function sinkParts(hs: HeatSink, p: Project): { base: Box; fins: Box[] } | null {
  const ax = sinkAxes(hs)
  if (!ax) return null
  const m = mountParts(hs)
  const cav = cavity(p)
  const t = p.enclosure.wall_thickness_m
  let centre: Record<Ax, number>
  let mountPlane: number
  if (m.kind === 'component') {
    const c = p.components.find((x) => x.id === m.ref)
    if (!c) return null
    centre = v3(c.position_m.x + c.size_m.x / 2, c.position_m.y + c.size_m.y / 2, 0)
    mountPlane = c.position_m.z + c.size_m.z
  } else {
    const f = m.ref as FaceName
    centre = hs.center_m ? { ...hs.center_m } : v3(cav.x / 2, cav.y / 2, cav.z / 2)
    mountPlane = FACE_HIGH[f] ? cav[ax.up] + t : -t
  }
  const box = (alongLo: number, alongHi: number, acrossLo: number, acrossHi: number, upLo: number, upHi: number): Box => {
    const lo = v3(0, 0, 0), hi = v3(0, 0, 0)
    lo[ax.along] = alongLo; hi[ax.along] = alongHi
    lo[ax.across] = acrossLo; hi[ax.across] = acrossHi
    const a = mountPlane + ax.upSign * upLo, b = mountPlane + ax.upSign * upHi
    lo[ax.up] = Math.min(a, b); hi[ax.up] = Math.max(a, b)
    return { lo, hi }
  }
  const a0 = centre[ax.along] - hs.length_m / 2, a1 = centre[ax.along] + hs.length_m / 2
  const w0 = centre[ax.across] - hs.width_m / 2
  const base = box(a0, a1, w0, w0 + hs.width_m, 0, hs.base_thickness_m)
  const g = finGeometry(hs)
  const fins: Box[] = []
  if (g.valid) {
    for (let i = 0; i < hs.fin_count; i++) {
      const s = w0 + i * (hs.fin_thickness_m + g.spacing)
      fins.push(box(a0, a1, s, s + hs.fin_thickness_m, hs.base_thickness_m, hs.base_thickness_m + hs.fin_height_m))
    }
  }
  return { base, fins }
}

export function sinkBounds(hs: HeatSink, p: Project): Box | null {
  const parts = sinkParts(hs, p)
  if (!parts) return null
  const lo = { ...parts.base.lo }, hi = { ...parts.base.hi }
  for (const f of parts.fins) for (const a of AXES) { lo[a] = Math.min(lo[a], f.lo[a]); hi[a] = Math.max(hi[a], f.hi[a]) }
  return { lo, hi }
}

/** Fin-direction options valid for a mount (component: x/y; wall: the two in-plane axes). */
export function finDirections(mount: string): Ax[] {
  const [kind, ref] = mount.split(':')
  if (kind === 'wall' && ref in FACE_NORMAL) return IN_PLANE[ref as FaceName]
  return ['x', 'y']
}

export const VERTICAL_HINT = 'Natural-convection correlations are validated for vertical channels: on a side wall, run the fins along Z.'
