import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useCurrentField, useStale, useWS } from '../store/workspace'
import type { Component, FaceName, Project } from '../types/project'
import type { ComponentResult } from '../types/results'
import { thermalColor, thermalInk, niceTicks, thermalRange } from '../lib/thermal'
import { fieldDataUrl, sampleField } from '../lib/field'
import { C0, fmt } from '../lib/units'
import { Icon, IconButton, Segmented } from './ui'
import { FACE_NORMAL, sinkBounds, sinkParts, ventBox, type Box } from '../lib/cooling'

export type View = 'top' | 'front' | 'side'
type Ax = 'x' | 'y' | 'z'
const VIEW_AXES: Record<View, { h: Ax; v: Ax; d: Ax; nearIsHigh: boolean; label: string }> = {
  top: { h: 'x', v: 'y', d: 'z', nearIsHigh: true, label: 'Top · XY' },
  front: { h: 'x', v: 'z', d: 'y', nearIsHigh: false, label: 'Front · XZ' },
  side: { h: 'y', v: 'z', d: 'x', nearIsHigh: true, label: 'Side · YZ' },
}
const FACE_AXIS: Record<FaceName, Ax> = { left: 'x', right: 'x', front: 'y', back: 'y', bottom: 'z', top: 'z' }
const FACE_HIGH: Record<FaceName, boolean> = { left: false, right: true, front: false, back: true, bottom: false, top: true }

export const KIND_FILL: Record<string, string> = {
  pcb: '#1f3b33', cpu: '#2e3440', gpu: '#2e3440', vrm: '#3a3326', transistor: '#3a2c2c',
  battery: '#2b3046', heatsink: '#343a42', generic: '#2c3038',
}
export const KIND_STROKE: Record<string, string> = {
  pcb: '#3f7a66', cpu: '#7d8899', gpu: '#7d8899', vrm: '#a08a5a', transistor: '#a07070',
  battery: '#6f7aa8', heatsink: '#8a939e', generic: '#737b87',
}

const mm = (m: number) => m * 1000
const RULER = 20

interface Drag {
  kind: 'move' | 'resize' | 'pan'
  id?: string
  handle?: string
  startX: number
  startY: number
  orig?: Component
  origPan?: { x: number; y: number }
  started: boolean
}

export function Canvas2D({ resultsMode = false }: { resultsMode?: boolean }) {
  const project = useWS((s) => s.project)!
  const selection = useWS((s) => s.selection)
  const select = useWS((s) => s.select)
  const update = useWS((s) => s.update)
  const beginGesture = useWS((s) => s.beginGesture)
  const steady = useWS((s) => s.steady)
  const showResultsPref = useWS((s) => s.showResults)
  const setShowResults = useWS((s) => s.setShowResults)
  const stale = useStale()

  const view = useWS((s) => (s.canvasView === '3d' ? 'top' : s.canvasView))
  const setView = useWS((s) => s.setCanvasView)
  const [zoom, setZoom] = useState(3) // px per mm
  const [pan, setPan] = useState({ x: 80, y: 500 })
  const [snap, setSnap] = useState(true)
  const [grid, setGrid] = useState(true)
  const [showLinks, setShowLinks] = useState(true)
  const [cursor, setCursor] = useState<{ h: number; v: number } | null>(null)
  const [guides, setGuides] = useState<{ h: number[]; v: number[] }>({ h: [], v: [] })
  const [hover, setHover] = useState<string | null>(null)
  const [size, setSize] = useState({ w: 0, h: 0 })
  const wrap = useRef<HTMLDivElement>(null)
  const svg = useRef<SVGSVGElement>(null)
  const drag = useRef<Drag | null>(null)
  const fitted = useRef<string | null>(null)
  const userMoved = useRef(false)

  const A = VIEW_AXES[view]
  const t = mm(project.enclosure.wall_thickness_m)
  const ext = { x: mm(project.enclosure.size_m.x), y: mm(project.enclosure.size_m.y), z: mm(project.enclosure.size_m.z) }
  const cav = { x: ext.x - 2 * t, y: ext.y - 2 * t, z: ext.z - 2 * t }
  const SNAP = 1 // mm

  const results = steady?.result.status === 'converged' ? steady.result : null
  const showResults = !!results && (resultsMode || showResultsPref)
  const resById = useMemo(() => {
    const m = new Map<string, ComponentResult>()
    results?.components.forEach((c) => m.set(c.id, c))
    return m
  }, [results])
  const currentField = useCurrentField()
  const fieldOverlay = useWS((s) => s.fieldOverlay)
  // a solved 2D field replaces the uniform colour of its plate in the top view (same colour scale)
  const field = showResults && fieldOverlay && view === 'top' && currentField?.target.startsWith('component:') && currentField.plane_axes.join('') === 'xy'
    ? currentField : null
  const fieldId = field ? field.target.slice('component:'.length) : null
  const tRange = useMemo(() => {
    const r = thermalRange(results)
    return r && field ? { lo: Math.min(r.lo, field.stats.min_k), hi: Math.max(r.hi, field.stats.max_k) } : r
  }, [results, field])

  // ---- viewport ------------------------------------------------------------------------
  useLayoutEffect(() => {
    const el = wrap.current
    if (!el) return
    const ro = new ResizeObserver(([e]) => setSize({ w: e.contentRect.width, h: e.contentRect.height }))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const fit = useCallback(() => {
    const w = ext[A.h], h = ext[A.v]
    const TOOLBAR = 44, BOTTOM = 56
    const availW = size.w - RULER - 100, availH = size.h - RULER - TOOLBAR - BOTTOM - 40
    const z = Math.max(0.2, Math.min(availW / w, availH / h))
    setZoom(z)
    const top = RULER + TOOLBAR + 20
    setPan({ x: RULER + (size.w - RULER - w * z) / 2 + t * z, y: top + (availH + h * z) / 2 - t * z })
  }, [ext.x, ext.y, ext.z, A.h, A.v, size.w, size.h, t])

  // Fit on first layout, on view change, and on resize until the user pans or zooms.
  useEffect(() => {
    if (size.w < 100 || size.h < 100) return
    const key = `${project.id}:${view}`
    if (fitted.current !== key) { fitted.current = key; userMoved.current = false; fit(); return }
    if (!userMoved.current) fit()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project.id, view, size.w, size.h])

  const toScreen = (h: number, v: number) => ({ x: pan.x + h * zoom, y: pan.y - v * zoom })
  const toWorld = (sx: number, sy: number) => ({ h: (sx - pan.x) / zoom, v: (pan.y - sy) / zoom })
  const local = (e: { clientX: number; clientY: number }) => {
    const r = svg.current!.getBoundingClientRect()
    return { x: e.clientX - r.left, y: e.clientY - r.top }
  }

  const onWheel = (e: React.WheelEvent) => {
    const p = local(e)
    const factor = Math.exp(-e.deltaY * 0.0015)
    userMoved.current = true
    const nz = Math.min(60, Math.max(0.2, zoom * factor))
    const w = toWorld(p.x, p.y)
    setZoom(nz)
    setPan({ x: p.x - w.h * nz, y: p.y + w.v * nz })
  }
  // React's onWheel is passive; block page scroll natively.
  useEffect(() => {
    const el = svg.current
    if (!el) return
    const block = (e: WheelEvent) => e.preventDefault()
    el.addEventListener('wheel', block, { passive: false })
    return () => el.removeEventListener('wheel', block)
  }, [])

  // ---- geometry helpers ------------------------------------------------------------------
  const rectOf = (c: Component) => {
    const p = { x: mm(c.position_m.x), y: mm(c.position_m.y), z: mm(c.position_m.z) }
    const s = { x: mm(c.size_m.x), y: mm(c.size_m.y), z: mm(c.size_m.z) }
    return { h0: p[A.h], v0: p[A.v], w: s[A.h], hgt: s[A.v], d0: p[A.d], dd: s[A.d] }
  }

  const ordered = useMemo(() => {
    const arr = [...project.components]
    arr.sort((a, b) => {
      const da = mm(a.position_m[A.d]) + (A.nearIsHigh ? mm(a.size_m[A.d]) : 0)
      const db = mm(b.position_m[A.d]) + (A.nearIsHigh ? mm(b.size_m[A.d]) : 0)
      return A.nearIsHigh ? da - db : db - da
    })
    return arr
  }, [project.components, A])

  const overlapping = useMemo(() => {
    const bad = new Set<string>()
    const cs = project.components
    for (let i = 0; i < cs.length; i++) for (let j = i + 1; j < cs.length; j++) {
      const a = cs[i], b = cs[j]
      const ov = (['x', 'y', 'z'] as Ax[]).every((k) =>
        Math.min(a.position_m[k] + a.size_m[k], b.position_m[k] + b.size_m[k]) - Math.max(a.position_m[k], b.position_m[k]) > 1e-7)
      if (ov) { bad.add(a.id); bad.add(b.id) }
    }
    return bad
  }, [project.components])

  // ---- interaction ----------------------------------------------------------------------
  const snapVal = (v: number) => (snap ? Math.round(v / SNAP) * SNAP : v)

  const alignTargets = (excludeId: string) => {
    const hs = [0, cav[A.h], cav[A.h] / 2], vs = [0, cav[A.v], cav[A.v] / 2]
    for (const c of project.components) {
      if (c.id === excludeId) continue
      const r = rectOf(c)
      hs.push(r.h0, r.h0 + r.w, r.h0 + r.w / 2)
      vs.push(r.v0, r.v0 + r.hgt, r.v0 + r.hgt / 2)
    }
    return { hs, vs }
  }

  const onPointerDown = (e: React.PointerEvent, id?: string, handle?: string) => {
    if (e.button === 1 || (e.button === 0 && !id) || e.altKey) {
      if (e.button === 0 && !id && !e.altKey) select({ type: 'none' })
      drag.current = { kind: 'pan', startX: e.clientX, startY: e.clientY, origPan: pan, started: false }
    } else if (id && e.button === 0) {
      e.stopPropagation()
      const c = project.components.find((x) => x.id === id)!
      select({ type: 'component', id })
      drag.current = { kind: handle ? 'resize' : 'move', id, handle, startX: e.clientX, startY: e.clientY, orig: structuredClone(c), started: false }
    } else return
    ;(e.target as Element).setPointerCapture?.(e.pointerId)
  }

  const onPointerMove = (e: React.PointerEvent) => {
    const p = local(e)
    const w = toWorld(p.x, p.y)
    setCursor(w)
    const d = drag.current
    if (!d) return
    const dxs = e.clientX - d.startX, dys = e.clientY - d.startY
    if (!d.started && Math.hypot(dxs, dys) < 3) return
    if (d.kind === 'pan') { d.started = true; userMoved.current = true; setPan({ x: d.origPan!.x + dxs, y: d.origPan!.y + dys }); return }
    if (!d.started) { d.started = true; beginGesture() }
    const o = d.orig!
    const dh = dxs / zoom, dv = -dys / zoom
    const ro = rectOf(o)
    const thr = 6 / zoom
    const { hs, vs } = alignTargets(o.id)
    const gH: number[] = [], gV: number[] = []

    const align = (cands: number[], targets: number[], out: number[]) => {
      let best: { delta: number; at: number } | null = null
      for (const c of cands) for (const tg of targets) {
        const dd = tg - c
        if (Math.abs(dd) <= thr && (!best || Math.abs(dd) < Math.abs(best.delta))) best = { delta: dd, at: tg }
      }
      if (best) out.push(best.at)
      return best?.delta ?? null
    }

    let h0 = ro.h0, v0 = ro.v0, w0 = ro.w, hh = ro.hgt
    if (d.kind === 'move') {
      h0 = ro.h0 + dh; v0 = ro.v0 + dv
      const ah = e.shiftKey ? null : align([h0, h0 + w0, h0 + w0 / 2], hs, gH)
      const av = e.shiftKey ? null : align([v0, v0 + hh, v0 + hh / 2], vs, gV)
      h0 = ah !== null ? h0 + ah : snapVal(h0)
      v0 = av !== null ? v0 + av : snapVal(v0)
      h0 = Math.min(Math.max(0, h0), cav[A.h] - w0)
      v0 = Math.min(Math.max(0, v0), cav[A.v] - hh)
    } else {
      const hd = d.handle!
      const MIN = 0.5
      if (hd.includes('e')) { let r = snapVal(ro.h0 + ro.w + dh); const a = align([r], hs, gH); if (a !== null) r += a; w0 = Math.max(MIN, Math.min(r, cav[A.h]) - ro.h0) }
      if (hd.includes('w')) { let l = snapVal(ro.h0 + dh); const a = align([l], hs, gH); if (a !== null) l += a; l = Math.max(0, Math.min(l, ro.h0 + ro.w - MIN)); h0 = l; w0 = ro.h0 + ro.w - l }
      if (hd.includes('n')) { let tp = snapVal(ro.v0 + ro.hgt + dv); const a = align([tp], vs, gV); if (a !== null) tp += a; hh = Math.max(MIN, Math.min(tp, cav[A.v]) - ro.v0) }
      if (hd.includes('s')) { let b = snapVal(ro.v0 + dv); const a = align([b], vs, gV); if (a !== null) b += a; b = Math.max(0, Math.min(b, ro.v0 + ro.hgt - MIN)); v0 = b; hh = ro.v0 + ro.hgt - b }
    }
    setGuides({ h: gH, v: gV })
    update((doc) => {
      const c = doc.components.find((x) => x.id === o.id)
      if (!c) return
      c.position_m[A.h] = +(h0 / 1000).toFixed(7)
      c.position_m[A.v] = +(v0 / 1000).toFixed(7)
      c.size_m[A.h] = +(w0 / 1000).toFixed(7)
      c.size_m[A.v] = +(hh / 1000).toFixed(7)
    }, { history: false })
  }

  const onPointerUp = () => {
    drag.current = null
    setGuides({ h: [], v: [] })
  }

  // keyboard
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (e.target as HTMLElement)?.isContentEditable) return
      if (!wrap.current?.isConnected) return
      if (e.key === 'f' && !e.ctrlKey && !e.metaKey) { userMoved.current = false; fit(); return }
      if (e.key === 'g' && !e.ctrlKey) { setGrid((v) => !v); return }
      if (e.key === '1' && !e.ctrlKey) { setView('top'); return }
      if (e.key === '2' && !e.ctrlKey) { setView('front'); return }
      if (e.key === '3' && !e.ctrlKey) { setView('side'); return }
      if (e.key === '4' && !e.ctrlKey) { setView('3d'); return }
      if (selection.type !== 'component') return
      const id = selection.id
      const step = e.shiftKey ? 10 : 1
      const nudge: Record<string, [number, number]> = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] }
      if (nudge[e.key]) {
        e.preventDefault()
        const [dh, dv] = nudge[e.key]
        update((doc) => {
          const c = doc.components.find((x) => x.id === id)
          if (!c) return
          const nh = Math.min(Math.max(0, mm(c.position_m[A.h]) + dh), cav[A.h] - mm(c.size_m[A.h]))
          const nv = Math.min(Math.max(0, mm(c.position_m[A.v]) + dv), cav[A.v] - mm(c.size_m[A.v]))
          c.position_m[A.h] = nh / 1000
          c.position_m[A.v] = nv / 1000
        })
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [selection, update, fit, A, cav.x, cav.y, cav.z])

  // ---- rendering -------------------------------------------------------------------------
  const outer = { a: toScreen(-t, ext[A.v] - t), b: toScreen(ext[A.h] - t, -t) }
  const inner = { a: toScreen(0, cav[A.v]), b: toScreen(cav[A.h], 0) }
  const sel = selection.type === 'component' ? project.components.find((c) => c.id === selection.id) : undefined

  const minorStep = zoom >= 6 ? 1 : zoom >= 1.5 ? 5 : 10
  const majorStep = minorStep * (minorStep === 1 ? 10 : minorStep === 5 ? 2 : 5)

  const faceLabels = faceLabelPositions(view, ext, t, cav)

  return (
    <div ref={wrap} className="relative h-full w-full overflow-hidden bg-bg select-none" aria-label="2D design canvas">
      <svg
        ref={svg}
        width={size.w}
        height={size.h}
        className="block touch-none"
        role="application"
        aria-roledescription="design canvas"
        aria-label={`${A.label} view of the enclosure. Drag components to position, use handles to resize. Arrow keys nudge the selection.`}
        onWheel={onWheel}
        onPointerDown={(e) => onPointerDown(e)}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerLeave={() => setCursor(null)}
        style={{ cursor: drag.current?.kind === 'pan' ? 'grabbing' : 'default' }}
      >
        <defs>
          <pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <line x1="0" y1="0" x2="0" y2="6" stroke="#4a515e" strokeWidth="1" />
          </pattern>
          <pattern id="hatch-danger" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <line x1="0" y1="0" x2="0" y2="5" stroke="#f06464" strokeWidth="1.2" />
          </pattern>
          <marker id="arr" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M0 0 8 4 0 8z" fill="#a3aab6" />
          </marker>
          <marker id="arr-flow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">
            <path d="M0 0 8 4 0 8z" fill="#5b9bff" />
          </marker>
        </defs>

        {/* grid */}
        {grid && <GridLines size={size} pan={pan} zoom={zoom} minor={minorStep} major={majorStep} />}

        {/* enclosure */}
        <g onPointerDown={(e) => { if (e.button === 0 && !e.altKey) { e.stopPropagation(); select({ type: 'enclosure' }) ; drag.current = { kind: 'pan', startX: e.clientX, startY: e.clientY, origPan: pan, started: false } } }}>
          <rect x={outer.a.x} y={outer.a.y} width={outer.b.x - outer.a.x} height={outer.b.y - outer.a.y}
            fill="url(#hatch)" stroke={selection.type === 'enclosure' ? '#5b9bff' : '#6b7383'} strokeWidth={selection.type === 'enclosure' ? 1.5 : 1} />
        </g>
        <rect x={inner.a.x} y={inner.a.y} width={inner.b.x - inner.a.x} height={inner.b.y - inner.a.y} fill="#101318" stroke="#6b7383" strokeWidth={1} pointerEvents="none" />

        {/* face labels & boundary types */}
        {faceLabels.map((f) => {
          const p = toScreen(f.h, f.v)
          const fb = project.enclosure.faces[f.face]
          const txt = `${f.face.toUpperCase()} · ${fb.type === 'ambient' ? 'ambient' : fb.type === 'adiabatic' ? 'adiabatic' : `fixed ${fmt((fb.temperature_k ?? 0) - C0, 0)} °C`}`
          return (
            <text key={f.face} x={p.x} y={p.y} textAnchor="middle" dominantBaseline="middle" fontSize={10}
              fill={fb.type === 'ambient' ? '#858d9b' : '#e8a640'} letterSpacing="0.06em"
              transform={f.rot ? `rotate(${f.rot} ${p.x} ${p.y})` : undefined} pointerEvents="none">{txt}</text>
          )
        })}

        {/* components */}
        {ordered.map((c) => {
          const r = rectOf(c)
          const p0 = toScreen(r.h0, r.v0 + r.hgt)
          const w = r.w * zoom, h = r.hgt * zoom
          const res = resById.get(c.id)
          const frac = res && tRange ? (res.case_temperature_k - tRange.lo) / (tRange.hi - tRange.lo) : 0
          const fill = showResults && res ? thermalColor(frac) : KIND_FILL[c.kind] ?? KIND_FILL.generic
          const ink = showResults && res ? thermalInk(frac) : '#e7e9ed'
          const isSel = sel?.id === c.id
          // labels keep a halo in the part's own fill so a cut-out under the text does not break it
          const halo = (c.cutouts ?? []).length ? { paintOrder: 'stroke' as const, stroke: fill, strokeWidth: 3, strokeLinejoin: 'round' as const } : undefined
          const bad = overlapping.has(c.id)
          const exceeded = showResults && res?.status === 'exceeded'
          const label = field && fieldId === c.id
            ? `field ${fmt(field.stats.min_k - C0, 0)}–${fmt(field.stats.max_k - C0, 0)} °C`
            : showResults && res
            ? `${fmt(res.case_temperature_k - C0, 1)} °C`
            : c.power_w ? `${fmt(c.power_w, c.power_w < 10 ? 1 : 0)} W` : ''
          return (
            <g key={c.id}
              onPointerDown={(e) => onPointerDown(e, c.id)}
              onPointerEnter={() => setHover(c.id)} onPointerLeave={() => setHover(null)}
              style={{ cursor: 'move' }}
              opacity={showResults && stale ? 0.75 : 1}
            >
              <rect x={p0.x} y={p0.y} width={Math.max(w, 1)} height={Math.max(h, 1)} fill={fill}
                stroke={bad ? '#f06464' : exceeded ? '#f06464' : isSel ? '#5b9bff' : showResults ? '#0d0f12' : KIND_STROKE[c.kind] ?? '#737b87'}
                strokeWidth={isSel || bad || exceeded ? 1.5 : 1} strokeDasharray={exceeded ? '4 2' : undefined} />
              {field && fieldId === c.id && tRange && (() => {
                // field covers the plate rectangle (origin = plate corner, same cavity coordinates)
                const a = toScreen(mm(field.origin_m[0]), mm(field.origin_m[1] + field.size_m[1]))
                return <image href={fieldDataUrl(field.temperature_k, tRange.lo, tRange.hi)} x={a.x + 0.5} y={a.y + 0.5}
                  width={Math.max(field.size_m[0] * 1000 * zoom - 1, 1)} height={Math.max(field.size_m[1] * 1000 * zoom - 1, 1)}
                  preserveAspectRatio="none" pointerEvents="none" />
              })()}
              {view === 'top' && (c.cutouts ?? []).length > 0 && (
                // through-thickness cut-outs: drawn as openings onto the cavity floor, clipped to the outline
                <g pointerEvents="none">
                  <clipPath id={`clip-${c.id}`}><rect x={p0.x} y={p0.y} width={Math.max(w, 1)} height={Math.max(h, 1)} /></clipPath>
                  <g clipPath={`url(#clip-${c.id})`}>
                    {(c.cutouts ?? []).map((k, i) => {
                      const ctr = toScreen(mm(c.position_m.x + k.center_x_m), mm(c.position_m.y + k.center_y_m))
                      const cw = k.width_m * 1000 * zoom
                      const style = { fill: '#101318', stroke: isSel ? '#5b9bff' : '#737b87' }
                      return k.shape === 'circle'
                        ? <circle key={i} cx={ctr.x} cy={ctr.y} r={Math.max(cw / 2, 0.75)} strokeWidth={1} style={style} />
                        : <rect key={i} x={ctr.x - cw / 2} y={ctr.y - (k.height_m * 1000 * zoom) / 2} width={Math.max(cw, 0.75)}
                            height={Math.max(k.height_m * 1000 * zoom, 0.75)} strokeWidth={1} style={style} />
                    })}
                  </g>
                </g>
              )}
              {bad && <rect x={p0.x} y={p0.y} width={w} height={h} fill="url(#hatch-danger)" opacity={0.5} pointerEvents="none" />}
              {w > 34 && h > 14 && (
                <text x={p0.x + 4} y={p0.y + 11} fontSize={10} fill={ink} pointerEvents="none" fontWeight={500} style={halo}>
                  {clip(c.name, w / 6)}
                </text>
              )}
              {w > 34 && h > 26 && label && (
                <text x={p0.x + 4} y={p0.y + 23} fontSize={10} fill={ink} opacity={0.85} pointerEvents="none" style={halo}>
                  {label}{exceeded ? ' ⚠' : ''}
                </text>
              )}
            </g>
          )
        })}

        {/* fans */}
        {project.fans.map((fan) => <FanGlyph key={fan.id} fan={fan} view={view} cav={cav} t={t} toScreen={toScreen}
          selected={selection.type === 'fan' && selection.id === fan.id} onSelect={() => select({ type: 'fan', id: fan.id })} />)}

        {/* heat sinks (base + fins, projected) */}
        {project.heat_sinks.map((hs) => {
          const parts = sinkParts(hs, project)
          if (!parts) return null
          const isSel = selection.type === 'heatsink' && selection.id === hs.id
          const r = results?.heat_sinks?.find((x) => x.id === hs.id)
          const fill = showResults && r && tRange ? thermalColor((r.base_temperature_k - tRange.lo) / (tRange.hi - tRange.lo)) : 'var(--color-raised)'
          const stroke = isSel ? 'var(--color-accent)' : showResults && r ? 'var(--color-bg)' : 'var(--color-fg-subtle)'
          const rect = (b: Box, k: string, w = 1) => {
            const a = toScreen(mm(b.lo[A.h]), mm(b.hi[A.v])), c = toScreen(mm(b.hi[A.h]), mm(b.lo[A.v]))
            return <rect key={k} x={a.x} y={a.y} width={Math.max(c.x - a.x, 0.75)} height={Math.max(c.y - a.y, 0.75)} strokeWidth={w} style={{ fill, stroke }} />
          }
          return (
            <g key={hs.id} onPointerDown={(e) => { e.stopPropagation(); select({ type: 'heatsink', id: hs.id }) }}
              onPointerEnter={() => setHover(`hs:${hs.id}`)} onPointerLeave={() => setHover(null)}
              style={{ cursor: 'pointer' }} opacity={showResults && stale ? 0.75 : 0.95}>
              <title>{hs.name}{r ? ` · base ${fmt(r.base_temperature_k - C0, 1)} °C` : ''}</title>
              {rect(parts.base, 'base', isSel ? 1.5 : 1)}
              {parts.fins.map((f, i) => rect(f, `f${i}`, isSel ? 1.25 : 0.75))}
              {(() => {
                // name tag above the sink (it covers its component in the top view)
                const bb = sinkBounds(hs, project)!
                const tl = toScreen(mm(bb.lo[A.h]), mm(bb.hi[A.v]))
                const wpx = (bb.hi[A.h] - bb.lo[A.h]) * 1000 * zoom
                if (wpx < 50 && !isSel) return null
                return <text x={tl.x} y={tl.y - 4} fontSize={10} pointerEvents="none"
                  style={{ fill: isSel ? 'var(--color-accent)' : 'var(--color-fg)', paintOrder: 'stroke', stroke: 'var(--color-bg)', strokeWidth: 3, strokeLinejoin: 'round' }}>
                  {hs.name}{showResults && r ? ` · ${fmt(r.base_temperature_k - C0, 1)} °C` : ''}</text>
              })()}
            </g>
          )
        })}

        {/* vent openings */}
        {project.vents.map((v) => {
          const b = ventBox(v, project)
          const isSel = selection.type === 'vent' && selection.id === v.id
          const col = isSel ? 'var(--color-accent)' : 'var(--color-info)'
          const a = toScreen(mm(b.lo[A.h]), mm(b.hi[A.v])), c = toScreen(mm(b.hi[A.h]), mm(b.lo[A.v]))
          const faceOn = FACE_NORMAL[v.face] === A.d
          return (
            <g key={v.id} onPointerDown={(e) => { e.stopPropagation(); select({ type: 'vent', id: v.id }) }} style={{ cursor: 'pointer' }}>
              <title>{v.name} · {v.face} face</title>
              <rect x={a.x - 3} y={a.y - 3} width={c.x - a.x + 6} height={c.y - a.y + 6} fill="transparent" />
              <rect x={a.x} y={a.y} width={Math.max(c.x - a.x, 1)} height={Math.max(c.y - a.y, 1)} strokeWidth={isSel ? 1.75 : 1.25}
                strokeDasharray={faceOn ? '4 2' : undefined} style={{ fill: faceOn ? 'transparent' : 'var(--color-bg)', stroke: col }} />
              {(isSel || faceOn) && <text x={(a.x + c.x) / 2} y={a.y - 4} textAnchor="middle" fontSize={10} style={{ fill: col, paintOrder: 'stroke', stroke: 'var(--color-bg)', strokeWidth: 3, strokeLinejoin: 'round' }}>{v.name}</text>}
            </g>
          )
        })}

        {/* connections */}
        {showLinks && project.connections.map((cn) => {
          const pa = endpoint(cn.a, cn.b, project, view, cav, t)
          const pb = endpoint(cn.b, cn.a, project, view, cav, t)
          if (!pa || !pb) return null
          const sa = toScreen(pa.h, pa.v), sb = toScreen(pb.h, pb.v)
          const isSel = selection.type === 'connection' && selection.id === cn.id
          return (
            <g key={cn.id} onPointerDown={(e) => { e.stopPropagation(); select({ type: 'connection', id: cn.id }) }} style={{ cursor: 'pointer' }}>
              <line x1={sa.x} y1={sa.y} x2={sb.x} y2={sb.y} stroke="transparent" strokeWidth={10} />
              <line x1={sa.x} y1={sa.y} x2={sb.x} y2={sb.y} stroke={isSel ? '#5b9bff' : '#c9a0ff'} strokeWidth={isSel ? 1.75 : 1.25} strokeDasharray="3 3" opacity={isSel ? 1 : 0.8} />
              <circle cx={sa.x} cy={sa.y} r={2.5} fill={isSel ? '#5b9bff' : '#c9a0ff'} />
              <circle cx={sb.x} cy={sb.y} r={2.5} fill={isSel ? '#5b9bff' : '#c9a0ff'} />
              {pb.badge && <text x={sb.x + 5} y={sb.y - 4} fontSize={9} fill="#c9a0ff">{pb.badge}</text>}
              {pa.badge && <text x={sa.x + 5} y={sa.y - 4} fontSize={9} fill="#c9a0ff">{pa.badge}</text>}
            </g>
          )
        })}

        {/* selection overlay: handles + dimensions */}
        {sel && (() => {
          const r = rectOf(sel)
          const a = toScreen(r.h0, r.v0 + r.hgt), b = toScreen(r.h0 + r.w, r.v0)
          const handles: [string, number, number][] = [
            ['nw', a.x, a.y], ['n', (a.x + b.x) / 2, a.y], ['ne', b.x, a.y], ['e', b.x, (a.y + b.y) / 2],
            ['se', b.x, b.y], ['s', (a.x + b.x) / 2, b.y], ['sw', a.x, b.y], ['w', a.x, (a.y + b.y) / 2],
          ]
          const cursorFor: Record<string, string> = { nw: 'nwse-resize', se: 'nwse-resize', ne: 'nesw-resize', sw: 'nesw-resize', n: 'ns-resize', s: 'ns-resize', e: 'ew-resize', w: 'ew-resize' }
          const left = toScreen(0, r.v0 + r.hgt / 2), bottom = toScreen(r.h0 + r.w / 2, 0)
          return (
            <g>
              <Dim x1={a.x} y1={a.y - 14} x2={b.x} y2={a.y - 14} text={`${fmt(r.w, r.w < 10 ? 1 : 0)}`} />
              <Dim x1={b.x + 14} y1={a.y} x2={b.x + 14} y2={b.y} text={`${fmt(r.hgt, r.hgt < 10 ? 1 : 0)}`} vertical />
              {r.h0 > 0.5 && <Dim x1={left.x} y1={left.y} x2={a.x} y2={left.y} text={fmt(r.h0, r.h0 < 10 ? 1 : 0)} subtle />}
              {r.v0 > 0.5 && <Dim x1={bottom.x} y1={bottom.y} x2={bottom.x} y2={b.y} text={fmt(r.v0, r.v0 < 10 ? 1 : 0)} vertical subtle />}
              {handles.map(([k, x, y]) => (
                <rect key={k} x={x - 3.5} y={y - 3.5} width={7} height={7} fill="#0d0f12" stroke="#5b9bff" strokeWidth={1.25}
                  style={{ cursor: cursorFor[k] }} onPointerDown={(e) => onPointerDown(e, sel.id, k)} />
              ))}
            </g>
          )
        })()}

        {/* alignment guides */}
        {guides.h.map((h, i) => { const p = toScreen(h, 0); return <line key={`gh${i}`} x1={p.x} y1={0} x2={p.x} y2={size.h} stroke="#ff5bd1" strokeWidth={1} pointerEvents="none" /> })}
        {guides.v.map((v, i) => { const p = toScreen(0, v); return <line key={`gv${i}`} x1={0} y1={p.y} x2={size.w} y2={p.y} stroke="#ff5bd1" strokeWidth={1} pointerEvents="none" /> })}

        {/* rulers */}
        <Rulers size={size} pan={pan} zoom={zoom} major={majorStep} minor={minorStep} hLabel={A.h} vLabel={A.v} cursor={cursor} />
      </svg>

      {/* toolbar */}
      <div className="absolute left-7 top-7 flex max-w-[calc(100%-40px)] flex-wrap items-center gap-1 rounded-sm border border-line bg-panel/95 p-1 backdrop-blur-[2px]">
        <ViewSwitch />
        <span className="mx-1 h-4 w-px bg-line" />
        <IconButton label="Toggle grid (G)" active={grid} onClick={() => setGrid(!grid)}><Icon.Grid size={14} /></IconButton>
        <IconButton label={`Snap to ${SNAP} mm grid`} active={snap} onClick={() => setSnap(!snap)}><Icon.Magnet size={14} /></IconButton>
        <IconButton label="Show thermal connections" active={showLinks} onClick={() => setShowLinks(!showLinks)}><Icon.Link size={14} /></IconButton>
        <IconButton label="Fit enclosure (F)" onClick={() => { userMoved.current = false; fit() }}><Icon.Fit size={14} /></IconButton>
        {!resultsMode && results && (
          <>
            <span className="mx-1 h-4 w-px bg-line" />
            <IconButton label={showResultsPref ? 'Hide temperature colouring' : 'Show temperature colouring'} active={showResultsPref} onClick={() => setShowResults(!showResultsPref)}><Icon.Thermo size={14} /></IconButton>
          </>
        )}
        <span className="ml-1 pr-1 text-xs tabular-nums text-fg-muted" aria-live="polite">{Math.round(zoom * 100) / 100} px/mm</span>
      </div>

      {/* legend */}
      {showResults && tRange && <Legend lo={tRange.lo} hi={tRange.hi} stale={stale} title="Component temperature"
        note={field ? `Lumped body temperatures (one colour per part), except ${field.name}: ${field.model === 'block' ? `top cell layer of its solved 3D field (${field.cells_3d?.join(' × ')} cells)` : `solved 2D field (${field.cells[0]} × ${field.cells[1]} cells)`}.`
          : 'Lumped body temperatures — one colour per component; no spatial field is implied.'} />}

      {/* hover tooltip */}
      {hover && (() => {
        const c = project.components.find((x) => x.id === hover)
        if (!c) return null
        const r = resById.get(c.id)
        return (
          <div className="pointer-events-none absolute right-3 top-7 max-w-[60%] rounded-sm border border-line bg-raised px-2.5 py-1.5 text-xs shadow-lg">
            <span className="text-fg font-medium">{c.name}</span>
            <span className="ml-2 text-fg-muted">{fmt(c.power_w, 2)} W · {fmt(mm(c.size_m.x), 1)}×{fmt(mm(c.size_m.y), 1)}×{fmt(mm(c.size_m.z), 1)} mm · z {fmt(mm(c.position_m.z), 1)} mm</span>
            {r && showResults && <span className="ml-2 text-fg">case {fmt(r.case_temperature_k - C0, 1)} °C{r.junction_temperature_k ? ` · junction ${fmt(r.junction_temperature_k - C0, 1)} °C` : ''}</span>}
            {field && fieldId === c.id && cursor && (() => {
              const v = sampleField(field.temperature_k, field.size_m[0], field.size_m[1], cursor.h / 1000 - field.origin_m[0], cursor.v / 1000 - field.origin_m[1])
              return <span className="ml-2 text-fg">{v === null ? 'cut-out' : `field here ${fmt(v - C0, 1)} °C`}</span>
            })()}
          </div>
        )
      })()}
    </div>
  )
}

function clip(s: string, n: number) {
  const k = Math.max(3, Math.floor(n))
  return s.length > k ? s.slice(0, k - 1) + '…' : s
}

function GridLines({ size, pan, zoom, minor, major }: { size: { w: number; h: number }; pan: { x: number; y: number }; zoom: number; minor: number; major: number }) {
  const lines: React.ReactNode[] = []
  const h0 = Math.floor(-pan.x / zoom / minor) * minor, h1 = (size.w - pan.x) / zoom
  for (let h = h0; h <= h1; h += minor) {
    const x = pan.x + h * zoom
    const isMajor = Math.abs(h % major) < 1e-6
    lines.push(<line key={`x${h}`} x1={x} y1={0} x2={x} y2={size.h} stroke={isMajor ? '#1c2028' : '#14171c'} strokeWidth={1} />)
  }
  const v0 = Math.floor((pan.y - size.h) / zoom / minor) * minor, v1 = pan.y / zoom
  for (let v = v0; v <= v1; v += minor) {
    const y = pan.y - v * zoom
    const isMajor = Math.abs(v % major) < 1e-6
    lines.push(<line key={`y${v}`} x1={0} y1={y} x2={size.w} y2={y} stroke={isMajor ? '#1c2028' : '#14171c'} strokeWidth={1} />)
  }
  const o = { x: pan.x, y: pan.y }
  return (
    <g pointerEvents="none">
      {lines}
      <line x1={o.x} y1={0} x2={o.x} y2={size.h} stroke="#2a3a5a" strokeWidth={1} />
      <line x1={0} y1={o.y} x2={size.w} y2={o.y} stroke="#2a3a5a" strokeWidth={1} />
    </g>
  )
}

function Rulers({ size, pan, zoom, major, minor, hLabel, vLabel, cursor }: {
  size: { w: number; h: number }; pan: { x: number; y: number }; zoom: number; major: number; minor: number
  hLabel: string; vLabel: string; cursor: { h: number; v: number } | null
}) {
  const ticks: React.ReactNode[] = []
  const step = major * zoom < 50 ? major * 2 : major
  for (let h = Math.floor(-pan.x / zoom / minor) * minor; h <= (size.w - pan.x) / zoom; h += minor) {
    const x = pan.x + h * zoom
    if (x < RULER) continue
    const isLbl = Math.abs(h % step) < 1e-6
    ticks.push(<line key={`rx${h}`} x1={x} y1={isLbl ? 8 : 14} x2={x} y2={RULER} stroke="#4a515e" />)
    if (isLbl) ticks.push(<text key={`tx${h}`} x={x + 3} y={10} fontSize={9} fill="#858d9b">{Math.round(h)}</text>)
  }
  for (let v = Math.floor((pan.y - size.h) / zoom / minor) * minor; v <= pan.y / zoom; v += minor) {
    const y = pan.y - v * zoom
    if (y < RULER) continue
    const isLbl = Math.abs(v % step) < 1e-6
    ticks.push(<line key={`ry${v}`} x1={isLbl ? 8 : 14} y1={y} x2={RULER} y2={y} stroke="#4a515e" />)
    if (isLbl) ticks.push(<text key={`ty${v}`} x={10} y={y - 3} fontSize={9} fill="#858d9b" transform={`rotate(-90 10 ${y - 3})`}>{Math.round(v)}</text>)
  }
  return (
    <g pointerEvents="none">
      <rect x={0} y={0} width={size.w} height={RULER} fill="#14171c" />
      <rect x={0} y={0} width={RULER} height={size.h} fill="#14171c" />
      <line x1={0} y1={RULER} x2={size.w} y2={RULER} stroke="#262b33" />
      <line x1={RULER} y1={0} x2={RULER} y2={size.h} stroke="#262b33" />
      {ticks}
      {cursor && <>
        <line x1={pan.x + cursor.h * zoom} y1={0} x2={pan.x + cursor.h * zoom} y2={RULER} stroke="#5b9bff" />
        <line x1={0} y1={pan.y - cursor.v * zoom} x2={RULER} y2={pan.y - cursor.v * zoom} stroke="#5b9bff" />
      </>}
      <rect x={0} y={0} width={RULER} height={RULER} fill="#14171c" />
      <text x={RULER + 8} y={size.h - 8} fontSize={10} fill="#858d9b">
        {cursor ? `${hLabel} ${cursor.h.toFixed(1)}  ${vLabel} ${cursor.v.toFixed(1)} mm` : 'mm · origin at inner cavity corner'}
      </text>
    </g>
  )
}

function Dim({ x1, y1, x2, y2, text, vertical, subtle }: { x1: number; y1: number; x2: number; y2: number; text: string; vertical?: boolean; subtle?: boolean }) {
  const mx = (x1 + x2) / 2, my = (y1 + y2) / 2
  const c = subtle ? '#858d9b' : '#a3aab6'
  return (
    <g pointerEvents="none">
      <line x1={x1} y1={y1} x2={x2} y2={y2} stroke={c} strokeWidth={0.75} markerStart="url(#arr)" markerEnd="url(#arr)" strokeDasharray={subtle ? '2 2' : undefined} />
      <rect x={vertical ? mx - 2 : mx - text.length * 3 - 3} y={vertical ? my - text.length * 3 - 3 : my - 7} width={vertical ? 4 : text.length * 6 + 6} height={vertical ? text.length * 6 + 6 : 14} fill="#0d0f12" opacity={vertical ? 0 : 0.9} />
      <text x={vertical ? mx + 4 : mx} y={vertical ? my : my} textAnchor={vertical ? 'start' : 'middle'} dominantBaseline="middle" fontSize={10} fill={subtle ? '#858d9b' : '#e7e9ed'}>{text}</text>
    </g>
  )
}

export function ViewSwitch() {
  const view = useWS((s) => s.canvasView)
  const setView = useWS((s) => s.setCanvasView)
  return (
    <Segmented ariaLabel="Canvas view" size="sm" value={view} onChange={setView}
      options={[{ value: 'top', label: 'Top', title: 'Top view, XY (1)' }, { value: 'front', label: 'Front', title: 'Front view, XZ (2)' },
        { value: 'side', label: 'Side', title: 'Side view, YZ (3)' }, { value: '3d', label: '3D', title: '3D view (4)' }]} />
  )
}

export function Legend({ lo, hi, stale, title, note }: { lo: number; hi: number; stale: boolean; title: string; note: string }) {
  const ticks = niceTicks(lo - C0, hi - C0, 5)
  return (
    <div className="pointer-events-none absolute bottom-3 right-3 w-[236px] rounded-sm border border-line bg-panel/95 px-3 py-2 text-xs" role="img"
      aria-label={`${title} scale from ${fmt(lo - C0)} to ${fmt(hi - C0)} °C`}>
      <div className="mb-1.5 flex items-baseline justify-between"><span className="micro">{title}</span><span className="text-fg-muted">°C</span></div>
      <div className="h-2.5 rounded-[1px]" style={{ background: `linear-gradient(to right, ${[0, 1, 2, 3, 4, 5, 6].map((i) => thermalColor(i / 6)).join(',')})` }} />
      <div className="relative mt-1 h-3.5">
        {ticks.map((tk) => {
          const f = (tk + C0 - lo) / (hi - lo)
          return <span key={tk} className="absolute -translate-x-1/2 tabular-nums text-fg-muted" style={{ left: `${f * 100}%` }}>{tk}</span>
        })}
      </div>
      <p className="mt-1 text-[10px] leading-tight text-fg-subtle">{note}</p>
      {stale && <p className="mt-1 text-[10px] leading-tight text-warn">Inputs changed since this run — re-run to update.</p>}
    </div>
  )
}

function faceLabelPositions(view: View, ext: Record<Ax, number>, t: number, cav: Record<Ax, number>) {
  const A = VIEW_AXES[view]
  const faces = (Object.keys(FACE_AXIS) as FaceName[]).filter((f) => FACE_AXIS[f] === A.h || FACE_AXIS[f] === A.v)
  return faces.map((f) => {
    const ax = FACE_AXIS[f]
    const hi = FACE_HIGH[f]
    if (ax === A.h) return { face: f, h: hi ? cav[A.h] + t + 9 : -t - 9, v: cav[A.v] / 2, rot: hi ? 90 : -90 }
    return { face: f, h: cav[A.h] / 2, v: hi ? cav[A.v] + t + 9 : -t - 9, rot: 0 }
  }).map((p) => ({ ...p, _ext: ext }))
}

function endpoint(ref: string, other: string, project: Project, view: View, cav: Record<Ax, number>, t: number):
  { h: number; v: number; badge?: string } | null {
  const A = VIEW_AXES[view]
  const centre = (r: string): { h: number; v: number } | null => {
    if (r.startsWith('component:')) {
      const c = project.components.find((x) => `component:${x.id}` === r)
      if (!c) return null
      return { h: mm(c.position_m[A.h] + c.size_m[A.h] / 2), v: mm(c.position_m[A.v] + c.size_m[A.v] / 2) }
    }
    if (r === 'air') return { h: cav[A.h] * 0.92, v: cav[A.v] * 0.9 }
    if (r.startsWith('heatsink:')) {
      const hs = project.heat_sinks.find((x) => `heatsink:${x.id}` === r)
      const bb = hs ? sinkBounds(hs, project) : null
      return bb ? { h: mm(bb.lo[A.h] + bb.hi[A.h]) / 2, v: mm(bb.lo[A.v] + bb.hi[A.v]) / 2 } : null
    }
    return null
  }
  if (ref.startsWith('wall:')) {
    const f = ref.slice(5) as FaceName
    const ax = FACE_AXIS[f]
    const o = centre(other) ?? { h: cav[A.h] / 2, v: cav[A.v] / 2 }
    const pos = FACE_HIGH[f] ? (ax === A.h ? cav[A.h] + t / 2 : cav[A.v] + t / 2) : -t / 2
    if (ax === A.h) return { h: pos, v: o.v }
    if (ax === A.v) return { h: o.h, v: pos }
    return { h: o.h + 6, v: o.v - 6, badge: `→ ${f} wall` }
  }
  const c = centre(ref)
  return c ? { ...c, badge: ref === 'air' ? 'air' : undefined } : null
}

function FanGlyph({ fan, view, cav, t, toScreen, selected, onSelect }: {
  fan: Project['fans'][number]; view: View; cav: Record<Ax, number>; t: number
  toScreen: (h: number, v: number) => { x: number; y: number }; selected: boolean; onSelect: () => void
}) {
  const A = VIEW_AXES[view]
  const ax = FACE_AXIS[fan.face]
  const hi = FACE_HIGH[fan.face]
  const pos = fan.position_m
    ? { x: mm(fan.position_m.x), y: mm(fan.position_m.y), z: mm(fan.position_m.z) }
    : { x: cav.x / 2, y: cav.y / 2, z: cav.z / 2 }
  const d = mm(fan.diameter_m)
  const col = selected ? '#5b9bff' : fan.enabled ? '#7fb2ff' : '#6b7383'
  const flowSign = hi ? -1 : 1 // inlet face: air flows inward
  if (ax === A.d) {
    const c = toScreen(pos[A.h], pos[A.v])
    const r = (d / 2) * Math.abs(toScreen(1, 0).x - toScreen(0, 0).x)
    return (
      <g onPointerDown={(e) => { e.stopPropagation(); onSelect() }} style={{ cursor: 'pointer' }}>
        <circle cx={c.x} cy={c.y} r={r} fill="none" stroke={col} strokeWidth={1.5} strokeDasharray={fan.enabled ? undefined : '3 2'} />
        <text x={c.x} y={c.y + r + 12} textAnchor="middle" fontSize={10} fill={col}>{fan.name}</text>
      </g>
    )
  }
  const along: Ax = ax === A.h ? A.v : A.h
  const wallPos = hi ? cav[ax] + t / 2 : -t / 2
  const p1 = ax === A.h ? toScreen(wallPos, pos[along] - d / 2) : toScreen(pos[along] - d / 2, wallPos)
  const p2 = ax === A.h ? toScreen(wallPos, pos[along] + d / 2) : toScreen(pos[along] + d / 2, wallPos)
  const mid = ax === A.h ? toScreen(wallPos, pos[along]) : toScreen(pos[along], wallPos)
  const arrowLen = 28
  const dir = ax === A.h ? { x: flowSign, y: 0 } : { x: 0, y: -flowSign }
  return (
    <g onPointerDown={(e) => { e.stopPropagation(); onSelect() }} style={{ cursor: 'pointer' }}>
      <line x1={p1.x} y1={p1.y} x2={p2.x} y2={p2.y} stroke="transparent" strokeWidth={14} />
      <line x1={p1.x} y1={p1.y} x2={p2.x} y2={p2.y} stroke={col} strokeWidth={4} strokeDasharray={fan.enabled ? undefined : '4 3'} />
      {fan.enabled && fan.operating_airflow_m3_s > 0 && (
        <line x1={mid.x + dir.x * 6} y1={mid.y + dir.y * 6} x2={mid.x + dir.x * arrowLen} y2={mid.y + dir.y * arrowLen}
          stroke="#5b9bff" strokeWidth={1.5} markerEnd="url(#arr-flow)" />
      )}
      <text x={mid.x + dir.x * (arrowLen + 6) + (ax === A.h ? 0 : 6)} y={mid.y + dir.y * (arrowLen + 6) + (ax === A.h ? -8 : 0)}
        textAnchor={ax === A.h ? (flowSign > 0 ? 'start' : 'end') : 'start'} fontSize={10} fill={col}
        stroke="#0d0f12" strokeWidth={3} paintOrder="stroke" strokeLinejoin="round">
        {fan.name}{fan.enabled ? '' : ' (off)'}
      </text>
    </g>
  )
}
