import polygonClipping from 'polygon-clipping'
import type { Component, Cutout } from '../types/project'

/** Plan-view outline of a component with through-thickness cut-outs. Local coordinates: x from the part's
 * left edge, y from its front edge (metres). Mirrors backend engine/outline.py. */

export function insideCut(c: Cutout, x: number, y: number): boolean {
  if (c.shape === 'circle') {
    const r = c.width_m / 2
    return (x - c.center_x_m) ** 2 + (y - c.center_y_m) ** 2 < r * r
  }
  return Math.abs(x - c.center_x_m) < c.width_m / 2 && Math.abs(y - c.center_y_m) < c.height_m / 2
}

/** Solid plan area (m²), by sampling a 200 × 200 lattice (display only; the solver uses its own exact value). */
export function solidArea(comp: Component): number {
  const { x: lx, y: ly } = comp.size_m
  const cuts = comp.cutouts ?? []
  if (!cuts.length) return lx * ly
  const n = 200
  let solid = 0
  for (let j = 0; j < n; j++) {
    const y = ((j + 0.5) / n) * ly
    for (let i = 0; i < n; i++) {
      const x = ((i + 0.5) / n) * lx
      if (!cuts.some((c) => insideCut(c, x, y))) solid++
    }
  }
  return (solid / (n * n)) * lx * ly
}

/** Problem with one cut-out (same rules as the backend), or null. */
export function cutoutIssue(comp: Component, c: Cutout): string | null {
  if (!(c.width_m > 0) || (c.shape === 'rect' && !(c.height_m > 0))) return 'Size must be positive.'
  const hw = c.width_m / 2, hh = c.shape === 'circle' ? hw : c.height_m / 2
  if (c.center_x_m + hw <= 0 || c.center_x_m - hw >= comp.size_m.x || c.center_y_m + hh <= 0 || c.center_y_m - hh >= comp.size_m.y)
    return 'Lies entirely outside the part.'
  return null
}

/** Solid outline as polygons with holes (difference of the footprint and the cut-outs), in local metres.
 * Each polygon is [outer ring, ...hole rings]; rings are closed lists of [x, y]. Circles use 48 segments. */
export function outlinePolygons(comp: Component): [number, number][][][] {
  const { x: lx, y: ly } = comp.size_m
  const rect: [number, number][][] = [[[0, 0], [lx, 0], [lx, ly], [0, ly], [0, 0]]]
  const cuts = comp.cutouts ?? []
  if (!cuts.length) return [rect]
  const polys = cuts.filter((c) => c.width_m > 0 && (c.shape === 'circle' || c.height_m > 0)).map((c): [number, number][][] => {
    if (c.shape === 'circle') {
      const r = c.width_m / 2, n = 48
      const ring: [number, number][] = Array.from({ length: n + 1 }, (_, i) => {
        const a = (2 * Math.PI * (i % n)) / n
        return [c.center_x_m + r * Math.cos(a), c.center_y_m + r * Math.sin(a)]
      })
      return [ring]
    }
    const x0 = c.center_x_m - c.width_m / 2, x1 = c.center_x_m + c.width_m / 2
    const y0 = c.center_y_m - c.height_m / 2, y1 = c.center_y_m + c.height_m / 2
    return [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]
  })
  return polygonClipping.difference(rect, ...polys) as [number, number][][][]
}
