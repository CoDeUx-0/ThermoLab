import { thermalColor } from './thermal'

/** Cell-centred 2D field helpers (rows = y from min to max, columns = x). null = cell cut out of the part. */
export type Field = (number | null)[][]

/** One stored frame of a transient field, encoded (frames_encoding "u16-base64"): value = lo_k + q·scale_k,
 * q = little-endian uint16 codes in base64, row-major ny × nx; 65535 = removed cell. */
export interface EncodedFrame { time_s: number; lo_k: number; scale_k: number; q: string }
export const U16_NULL = 65535

/** Decode one u16-base64 frame to a ny × nx field (null = removed cell). Throws if the size does not match. */
export function decodeFrame(fr: EncodedFrame, nx: number, ny: number): Field {
  const bin = atob(fr.q)
  if (bin.length !== 2 * nx * ny) throw new Error(`frame at t = ${fr.time_s} s: ${bin.length} bytes, expected ${2 * nx * ny}`)
  const out: Field = []
  for (let j = 0; j < ny; j++) {
    const row: (number | null)[] = new Array(nx)
    for (let i = 0; i < nx; i++) {
      const o = 2 * (j * nx + i)
      const q = bin.charCodeAt(o) | (bin.charCodeAt(o + 1) << 8)
      row[i] = q === U16_NULL ? null : fr.lo_k + q * fr.scale_k
    }
    out.push(row)
  }
  return out
}

/** RGBA image of the field, one pixel per cell, y up (row 0 at the bottom of the image). */
export function fieldImageData(T: Field, lo: number, hi: number): ImageData {
  const ny = T.length, nx = T[0]?.length ?? 0
  const img = new ImageData(nx, ny)
  const span = hi - lo || 1
  const lut: [number, number, number][] = []
  for (let k = 0; k <= 255; k++) {
    const m = thermalColor(k / 255).match(/\d+/g)!.map(Number)
    lut.push([m[0], m[1], m[2]])
  }
  for (let j = 0; j < ny; j++) {
    const row = T[j]
    const py = ny - 1 - j
    for (let i = 0; i < nx; i++) {
      const v = row[i]
      if (v === null) continue // cut out: transparent
      const f = Math.min(1, Math.max(0, (v - lo) / span))
      const c = lut[Math.round(f * 255)]
      const o = 4 * (py * nx + i)
      img.data[o] = c[0]; img.data[o + 1] = c[1]; img.data[o + 2] = c[2]; img.data[o + 3] = 255
    }
  }
  return img
}

/** PNG data URL of the field (for SVG <image>); cached per field object and range. */
const urlCache = new WeakMap<Field, Map<string, string>>()
export function fieldDataUrl(T: Field, lo: number, hi: number): string {
  const key = `${lo.toFixed(4)}:${hi.toFixed(4)}`
  let m = urlCache.get(T)
  if (!m) { m = new Map(); urlCache.set(T, m) }
  const hit = m.get(key)
  if (hit) return hit
  const img = fieldImageData(T, lo, hi)
  const c = document.createElement('canvas')
  c.width = img.width; c.height = img.height
  c.getContext('2d')!.putImageData(img, 0, 0)
  const url = c.toDataURL('image/png')
  m.set(key, url)
  return url
}

/**
 * Isotherm segments by marching squares on the cell-centre lattice.
 * Returns segments in fractional cell-index coordinates (x = i, y = j at cell centres).
 * Saddles are resolved with the mean of the four corners.
 */
export function isolines(T: Field, level: number): [number, number, number, number][] {
  const ny = T.length, nx = T[0]?.length ?? 0
  const out: [number, number, number, number][] = []
  const lerp = (a: number, b: number) => (level - a) / (b - a)
  for (let j = 0; j < ny - 1; j++) {
    for (let i = 0; i < nx - 1; i++) {
      const a0 = T[j][i], b0 = T[j][i + 1], c0 = T[j + 1][i + 1], d0 = T[j + 1][i]
      if (a0 === null || b0 === null || c0 === null || d0 === null) continue // square touches a cut-out
      const a = a0, b = b0, c = c0, d = d0
      const idx = (a > level ? 1 : 0) | (b > level ? 2 : 0) | (c > level ? 4 : 0) | (d > level ? 8 : 0)
      if (idx === 0 || idx === 15) continue
      // edge points: bottom (a-b), right (b-c), top (d-c), left (a-d)
      const B = (): [number, number] => [i + lerp(a, b), j]
      const R = (): [number, number] => [i + 1, j + lerp(b, c)]
      const Tp = (): [number, number] => [i + lerp(d, c), j + 1]
      const L = (): [number, number] => [i, j + lerp(a, d)]
      const seg = (p: [number, number], q: [number, number]) => out.push([p[0], p[1], q[0], q[1]])
      const centreHigh = (a + b + c + d) / 4 > level
      switch (idx) {
        case 1: case 14: seg(L(), B()); break
        case 2: case 13: seg(B(), R()); break
        case 3: case 12: seg(L(), R()); break
        case 4: case 11: seg(R(), Tp()); break
        case 6: case 9: seg(B(), Tp()); break
        case 7: case 8: seg(L(), Tp()); break
        case 5: if (centreHigh) { seg(L(), Tp()); seg(B(), R()) } else { seg(L(), B()); seg(R(), Tp()) } break
        case 10: if (centreHigh) { seg(L(), B()); seg(R(), Tp()) } else { seg(L(), Tp()); seg(B(), R()) } break
      }
    }
  }
  return out
}

/** Bilinear sample at physical plate coordinates (m, relative to the plate origin), clamped to cell centres.
 * Near cut-outs the nearest solid cell's value is used; null when the point is in a cut-out. */
export function sampleField(T: Field, lx: number, ly: number, x: number, y: number): number | null {
  const ny = T.length, nx = T[0].length
  const fi = Math.min(nx - 1, Math.max(0, (x / lx) * nx - 0.5))
  const fj = Math.min(ny - 1, Math.max(0, (y / ly) * ny - 0.5))
  const i0 = Math.min(nx - 2, Math.floor(fi)), j0 = Math.min(ny - 2, Math.floor(fj))
  const u = fi - i0, v = fj - j0
  const a = T[j0][i0], b = T[j0][i0 + 1], c = T[j0 + 1][i0 + 1], d = T[j0 + 1][i0]
  if (a === null || b === null || c === null || d === null) return T[Math.round(fj)][Math.round(fi)]
  return (1 - u) * (1 - v) * a + u * (1 - v) * b + u * v * c + (1 - u) * v * d
}
