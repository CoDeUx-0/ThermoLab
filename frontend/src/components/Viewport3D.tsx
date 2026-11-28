// 3D design / results viewport (Three.js). Units in the scene are millimetres; the origin is the
// inner cavity corner (same as the 2D views); +Z is up. Lumped model → one flat colour per
// component and per wall face: no interpolated field is drawn.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { CSS2DObject, CSS2DRenderer } from 'three/addons/renderers/CSS2DRenderer.js'
import { useStale, useWS } from '../store/workspace'
import { FACES, type Component, type FaceName, type Project } from '../types/project'
import type { ComponentResult, SteadyResult } from '../types/results'
import { thermalColor, thermalRange } from '../lib/thermal'
import { token } from '../lib/tokens'
import { C0, CFM_M3S, fmt } from '../lib/units'
import { Button, Empty, Icon, IconButton, Segmented } from './ui'
import { KIND_FILL, KIND_STROKE, Legend, ViewSwitch } from './Canvas2D'
import { sinkBounds, sinkParts, ventBox, ventEffectiveArea, type Box } from '../lib/cooling'
import { outlinePolygons } from '../lib/outline'

type Ax = 'x' | 'y' | 'z'
type WallMode = 'cutaway' | 'xray' | 'solid'
type Pick =
  | { type: 'component'; id: string }
  | { type: 'fan'; id: string }
  | { type: 'heatsink'; id: string }
  | { type: 'vent'; id: string }
  | { type: 'connection'; id: string }
  | { type: 'wall'; face: FaceName }

const FACE_AXIS: Record<FaceName, Ax> = { left: 'x', right: 'x', front: 'y', back: 'y', bottom: 'z', top: 'z' }
const FACE_HIGH: Record<FaceName, boolean> = { left: false, right: true, front: false, back: true, bottom: false, top: true }
const LINK = '#c9a0ff' // thermal-connection colour, shared with the 2D canvas
const WALL_NEUTRAL = '#4a515e'
const ISO_DIR = new THREE.Vector3(1.0, -1.35, 0.95).normalize()
const mm = (m: number) => m * 1000
const pickKey = (p: Pick | null) => (p ? (p.type === 'wall' ? `wall:${p.face}` : `${p.type}:${p.id}`) : '')

interface Engine {
  renderer: THREE.WebGLRenderer
  labels: CSS2DRenderer
  scene: THREE.Scene
  camera: THREE.PerspectiveCamera
  controls: OrbitControls
  content: THREE.Group
  walls: THREE.Mesh[]
  pickables: THREE.Object3D[]
  edges: Map<string, { mat: THREE.LineBasicMaterial; base: string }>
  dirty: boolean
  userMoved: boolean
  floor: THREE.Object3D | null
  tween: { from: THREE.Vector3; to: THREE.Vector3; tFrom: THREE.Vector3; tTo: THREE.Vector3; start: number; dur: number } | null
}

function disposeTree(o: THREE.Object3D) {
  o.traverse((n) => {
    if (n instanceof CSS2DObject) n.element.remove()
    const m = n as THREE.Mesh
    m.geometry?.dispose?.()
    const mat = m.material as THREE.Material | THREE.Material[] | undefined
    if (Array.isArray(mat)) mat.forEach((x) => x.dispose())
    else mat?.dispose?.()
  })
}

/** Wall slab extents (mm) — slabs tile the shell without overlapping. */
function wallBox(f: FaceName, cav: Record<Ax, number>, t: number): { min: THREE.Vector3; max: THREE.Vector3 } {
  const { x: cx, y: cy, z: cz } = cav
  switch (f) {
    case 'left': return { min: new THREE.Vector3(-t, -t, -t), max: new THREE.Vector3(0, cy + t, cz + t) }
    case 'right': return { min: new THREE.Vector3(cx, -t, -t), max: new THREE.Vector3(cx + t, cy + t, cz + t) }
    case 'front': return { min: new THREE.Vector3(0, -t, -t), max: new THREE.Vector3(cx, 0, cz + t) }
    case 'back': return { min: new THREE.Vector3(0, cy, -t), max: new THREE.Vector3(cx, cy + t, cz + t) }
    case 'bottom': return { min: new THREE.Vector3(0, 0, -t), max: new THREE.Vector3(cx, cy, 0) }
    case 'top': return { min: new THREE.Vector3(0, 0, cz), max: new THREE.Vector3(cx, cy, cz + t) }
  }
}

function boxMesh(min: THREE.Vector3, max: THREE.Vector3, mat: THREE.Material) {
  const s = new THREE.Vector3().subVectors(max, min)
  const geo = new THREE.BoxGeometry(Math.max(s.x, 0.05), Math.max(s.y, 0.05), Math.max(s.z, 0.05))
  const mesh = new THREE.Mesh(geo, mat)
  mesh.position.copy(min).add(s.multiplyScalar(0.5))
  return mesh
}

/** Component body: a box, or with cut-outs the extruded plan outline (holes and notches through z). */
function componentMesh(c: Component, p: THREE.Vector3, s: THREE.Vector3, mat: THREE.Material) {
  if (!(c.cutouts ?? []).length) return boxMesh(p, p.clone().add(s), mat)
  const shapes = outlinePolygons(c).map((poly) => {
    const toV = (ring: [number, number][]) => ring.map(([x, y]) => new THREE.Vector2(x * 1000, y * 1000))
    const shape = new THREE.Shape(toV(poly[0]))
    shape.holes = poly.slice(1).map((r) => new THREE.Path(toV(r)))
    return shape
  })
  const geo = new THREE.ExtrudeGeometry(shapes, { depth: Math.max(s.z, 0.05), bevelEnabled: false, curveSegments: 1 })
  const mesh = new THREE.Mesh(geo, mat)
  mesh.position.copy(p)
  return mesh
}

function edgesOf(mesh: THREE.Mesh, color: string, opts: { depthTest?: boolean; opacity?: number } = {}) {
  const mat = new THREE.LineBasicMaterial({ color, transparent: opts.opacity !== undefined, opacity: opts.opacity ?? 1, depthTest: opts.depthTest ?? true })
  const e = new THREE.LineSegments(new THREE.EdgesGeometry(mesh.geometry), mat)
  e.position.copy(mesh.position)
  e.rotation.copy(mesh.rotation)
  e.raycast = () => {}
  return { line: e, mat }
}

function label(html: string, cls: string, priority = 0) {
  const el = document.createElement('div')
  el.className = cls
  el.innerHTML = html
  const o = new CSS2DObject(el)
  o.center.set(0, 1)
  o.userData.priority = priority
  return o
}

/** Hide labels that would overlap a higher-priority label (screen space, after each render). */
function declutter(root: THREE.Object3D) {
  const items: { el: HTMLElement; pr: number }[] = []
  root.traverse((n) => { if (n instanceof CSS2DObject && n.element.style.display !== 'none') items.push({ el: n.element, pr: n.userData.priority ?? 0 }) })
  items.sort((a, b) => b.pr - a.pr)
  const placed: DOMRect[] = []
  for (const it of items) {
    it.el.style.visibility = ''
    const r = it.el.getBoundingClientRect()
    const hit = placed.some((q) => r.left < q.right + 2 && r.right > q.left - 2 && r.top < q.bottom + 1 && r.bottom > q.top - 1)
    if (hit) it.el.style.visibility = 'hidden'
    else placed.push(r)
  }
}

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!)

export default function Viewport3D({ resultsMode = false }: { resultsMode?: boolean }) {
  const project = useWS((s) => s.project)!
  const selection = useWS((s) => s.selection)
  const steady = useWS((s) => s.steady)
  const showResultsPref = useWS((s) => s.showResults)
  const setShowResults = useWS((s) => s.setShowResults)
  const stale = useStale()

  const [wallMode, setWallMode] = useState<WallMode>('cutaway')
  const [labelsOn, setLabelsOn] = useState(true)
  const [showLinks, setShowLinks] = useState(true)
  const [snap, setSnap] = useState(true)
  const [hover, setHover] = useState<Pick | null>(null)
  const [dragging, setDragging] = useState(false)
  const [glError, setGlError] = useState<string | null>(null)
  const [ready, setReady] = useState(0)
  const [attempt, setAttempt] = useState(0)

  const wrap = useRef<HTMLDivElement>(null)
  const eng = useRef<Engine | null>(null)

  const t = mm(project.enclosure.wall_thickness_m)
  const ext = { x: mm(project.enclosure.size_m.x), y: mm(project.enclosure.size_m.y), z: mm(project.enclosure.size_m.z) }
  const cav = useMemo(() => ({ x: ext.x - 2 * t, y: ext.y - 2 * t, z: ext.z - 2 * t }), [ext.x, ext.y, ext.z, t])

  const results: SteadyResult | null = steady?.result.status === 'converged' ? steady.result : null
  const showResults = !!results && (resultsMode || showResultsPref)
  const tRange = useMemo(() => thermalRange(results), [results])
  const resById = useMemo(() => {
    const m = new Map<string, ComponentResult>()
    results?.components.forEach((c) => m.set(c.id, c))
    return m
  }, [results])
  const nodeT = useMemo(() => {
    const m = new Map<string, number>()
    results?.nodes.forEach((n) => m.set(n.id, n.temperature_k))
    return m
  }, [results])
  const overlapping = useMemo(() => {
    const bad = new Set<string>()
    const cs = project.components
    for (let i = 0; i < cs.length; i++) for (let j = i + 1; j < cs.length; j++) {
      const a = cs[i], b = cs[j]
      if ((['x', 'y', 'z'] as Ax[]).every((k) => Math.min(a.position_m[k] + a.size_m[k], b.position_m[k] + b.size_m[k]) - Math.max(a.position_m[k], b.position_m[k]) > 1e-7)) { bad.add(a.id); bad.add(b.id) }
    }
    return bad
  }, [project.components])

  // Latest values for native event handlers.
  const latest = useRef({ project, selection, cav, snap, wallMode, showLinks })
  useLayoutEffect(() => { latest.current = { project, selection, cav, snap, wallMode, showLinks } })

  // ---- camera ------------------------------------------------------------------------------
  /** Smallest camera distance along `dir` that keeps all 8 outer corners inside the frustum (+ margin). */
  const fitDistance = useCallback((cam: THREE.PerspectiveCamera, dir: THREE.Vector3) => {
    const tanV = Math.tan(THREE.MathUtils.degToRad(cam.fov) / 2) * 0.84 // margin; top 16 % is toolbar
    const tanH = Math.tan(THREE.MathUtils.degToRad(cam.fov) / 2) * cam.aspect * 0.9
    const fwd = dir.clone().normalize()
    const right = new THREE.Vector3().crossVectors(new THREE.Vector3(0, 0, 1), fwd)
    if (right.lengthSq() < 1e-6) right.set(1, 0, 0)
    right.normalize()
    const up = new THREE.Vector3().crossVectors(fwd, right)
    let d = 0
    for (const sx of [-1, 1]) for (const sy of [-1, 1]) for (const sz of [-1, 1]) {
      const c = new THREE.Vector3(sx * ext.x / 2, sy * ext.y / 2, sz * ext.z / 2)
      const z = c.dot(fwd)
      d = Math.max(d, z + Math.abs(c.dot(right)) / tanH, z + Math.abs(c.dot(up)) / tanV)
    }
    return d
  }, [ext.x, ext.y, ext.z])

  const fit = useCallback((dir: THREE.Vector3 = ISO_DIR, animate = true) => {
    const e = eng.current
    if (!e) return
    e.userMoved = false
    const target = new THREE.Vector3(cav.x / 2, cav.y / 2, cav.z / 2)
    const to = target.clone().addScaledVector(dir, fitDistance(e.camera, dir))
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    if (!animate || reduce) {
      e.camera.position.copy(to)
      e.controls.target.copy(target)
      e.controls.update()
      e.dirty = true
      return
    }
    e.tween = { from: e.camera.position.clone(), to, tFrom: e.controls.target.clone(), tTo: target, start: performance.now(), dur: 280 }
  }, [cav.x, cav.y, cav.z, fitDistance])

  const fitRef = useRef(fit)
  useLayoutEffect(() => { fitRef.current = fit })

  // ---- engine setup (once per mount / retry) -------------------------------------------------
  useEffect(() => {
    const host = wrap.current
    if (!host) return
    let renderer: THREE.WebGLRenderer
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' })
    } catch {
      setGlError('This browser or device could not create a WebGL context.')
      return
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    renderer.setClearColor(token('bg'))
    renderer.domElement.className = 'absolute inset-0 block h-full w-full touch-none' // out of flow: its pixel size must never drive layout
    host.prepend(renderer.domElement)

    const labels = new CSS2DRenderer()
    labels.domElement.className = 'pointer-events-none absolute inset-0'
    host.appendChild(labels.domElement)

    const scene = new THREE.Scene()
    // Strong ambient + soft key light: faces stay distinguishable while flat thermal colours stay close to the legend.
    scene.add(new THREE.AmbientLight(0xffffff, 0.72 * Math.PI))
    const key = new THREE.DirectionalLight(0xffffff, 0.34 * Math.PI)
    key.position.set(0.35, -0.6, 1)
    scene.add(key)

    const camera = new THREE.PerspectiveCamera(30, 1, 1, 50000)
    camera.up.set(0, 0, 1)
    const controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.dampingFactor = 0.14
    controls.screenSpacePanning = true
    controls.zoomToCursor = true
    controls.minDistance = 10
    controls.maxDistance = 20000

    const content = new THREE.Group()
    scene.add(content)
    const e: Engine = { renderer, labels, scene, camera, controls, content, walls: [], pickables: [], edges: new Map(), dirty: true, userMoved: false, floor: null, tween: null }
    eng.current = e
    controls.addEventListener('change', () => { e.dirty = true })
    controls.addEventListener('start', () => { e.userMoved = true; e.tween = null })

    const lost = (ev: Event) => { ev.preventDefault(); setGlError('The graphics context was lost (GPU reset or too many 3D views open).') }
    renderer.domElement.addEventListener('webglcontextlost', lost)

    const resize = () => {
      const w = host.clientWidth, h = host.clientHeight
      if (w < 2 || h < 2) return
      renderer.setSize(w, h, false)
      labels.setSize(w, h)
      camera.aspect = w / h
      camera.updateProjectionMatrix()
      e.dirty = true
      if (!e.userMoved) fitRef.current(ISO_DIR, false) // keep framed until the user takes over
    }
    const ro = new ResizeObserver(resize)
    ro.observe(host)
    resize()

    const camLocal = new THREE.Vector3()
    let raf = 0
    const tick = (now: number) => {
      raf = requestAnimationFrame(tick)
      if (e.tween) {
        const k = Math.min(1, (now - e.tween.start) / e.tween.dur)
        const s = k * k * (3 - 2 * k)
        camera.position.lerpVectors(e.tween.from, e.tween.to, s)
        controls.target.lerpVectors(e.tween.tFrom, e.tween.tTo, s)
        if (k >= 1) e.tween = null
        e.dirty = true
      }
      if (controls.update()) e.dirty = true
      if (!e.dirty) return
      e.dirty = false
      // cutaway: ghost any wall whose outer side faces the camera
      const mode = latest.current.wallMode
      if (e.floor) e.floor.visible = camera.position.z > e.floor.position.z // never draw the grid over the model from below
      for (const w of e.walls) {
        const { normal, outer, baseOpacity } = w.userData as { normal: THREE.Vector3; outer: THREE.Vector3; baseOpacity: number }
        camLocal.subVectors(camera.position, outer)
        const facing = camLocal.dot(normal) > 0
        const ghost = mode === 'cutaway' && facing
        const mat = w.material as THREE.MeshLambertMaterial
        w.userData.ghost = ghost
        mat.opacity = ghost ? 0.06 : baseOpacity
        mat.transparent = ghost || baseOpacity < 1
        mat.depthWrite = !mat.transparent
        const edge = w.userData.edge as THREE.LineSegments | undefined
        if (edge) edge.visible = !ghost
      }
      renderer.render(scene, camera)
      labels.render(scene, camera)
      declutter(e.content)
    }
    raf = requestAnimationFrame(tick)
    setReady((n) => n + 1)

    return () => {
      cancelAnimationFrame(raf)
      ro.disconnect()
      renderer.domElement.removeEventListener('webglcontextlost', lost)
      controls.dispose()
      disposeTree(scene)
      renderer.dispose()
      renderer.domElement.remove()
      labels.domElement.remove()
      eng.current = null
    }
  }, [attempt])

  // Fit when the viewport is first ready and when another project is opened.
  const fittedFor = useRef<string | null>(null)
  useEffect(() => {
    if (!ready || fittedFor.current === `${project.id}:${ready}`) return
    fittedFor.current = `${project.id}:${ready}`
    fit(ISO_DIR, false)
  }, [ready, project.id, fit])

  // ---- scene content -------------------------------------------------------------------------
  useEffect(() => {
    const e = eng.current
    if (!e) return
    disposeTree(e.content)
    e.content.clear()
    e.walls = []
    e.pickables = []
    e.edges = new Map()
    const g = e.content
    const accent = token('accent'), danger = token('danger'), bg = token('bg')
    const frac = (T: number) => (tRange ? (T - tRange.lo) / (tRange.hi - tRange.lo) : 0)
    const selKey = 'id' in selection && selection.type !== 'material' ? `${selection.type}:${selection.id}` : ''
    const interiorHidden = wallMode === 'solid' // opaque shell: nothing inside is drawn as an overlay

    // floor grid (10 mm) and origin triad
    const span = Math.ceil(Math.max(ext.x, ext.y) * 1.6 / 10) * 10
    const grid = new THREE.GridHelper(span, span / 10, token('line-strong'), token('line'))
    grid.rotation.x = Math.PI / 2
    grid.position.set(cav.x / 2, cav.y / 2, -t - 0.2)
    ;(grid.material as THREE.Material).transparent = true
    ;(grid.material as THREE.Material).opacity = 0.7
    g.add(grid)
    e.floor = grid
    const axLen = Math.min(20, Math.min(cav.x, cav.y, cav.z) * 0.6)
    const axes = new THREE.AxesHelper(axLen)
    axes.setColors(new THREE.Color(danger), new THREE.Color(token('ok')), new THREE.Color(accent))
    g.add(axes)
    for (const [k, v] of (interiorHidden ? [] : [['X', [axLen + 2, 0, 0]], ['Y', [0, axLen + 2, 0]], ['Z', [0, 0, axLen + 2]]] as const)) {
      const lb = label(k, 'pointer-events-none text-[10px] font-semibold text-fg-muted', -1)
      lb.center.set(0.5, 0.5)
      lb.position.set(v[0], v[1], v[2])
      g.add(lb)
    }

    // enclosure walls
    for (const f of FACES) {
      const { min, max } = wallBox(f, cav, t)
      const fb = project.enclosure.faces[f]
      const node = `wall:${f}:${wallMode === 'cutaway' ? 'in' : 'out'}`
      const T = nodeT.get(node)
      const color = showResults && T !== undefined ? thermalColor(frac(T)) : WALL_NEUTRAL
      const baseOpacity = wallMode === 'xray' ? 0.16 : 1
      const mat = new THREE.MeshLambertMaterial({ color, transparent: baseOpacity < 1, opacity: baseOpacity, depthWrite: baseOpacity === 1, side: THREE.DoubleSide })
      const mesh = boxMesh(min, max, mat)
      const ax = FACE_AXIS[f], hi = FACE_HIGH[f]
      const normal = new THREE.Vector3(ax === 'x' ? 1 : 0, ax === 'y' ? 1 : 0, ax === 'z' ? 1 : 0).multiplyScalar(hi ? 1 : -1)
      const outer = mesh.position.clone()
      outer[ax] = hi ? max[ax] : min[ax]
      const isAdiabatic = fb.type === 'adiabatic'
      const edgeBase = isAdiabatic ? token('warn') : showResults ? bg : '#6b7383'
      const { line, mat: em } = edgesOf(mesh, edgeBase, { opacity: 0.9 })
      mesh.userData = { pick: { type: 'wall', face: f } satisfies Pick, normal, outer, baseOpacity, edge: line, ghost: false }
      e.edges.set(`wall:${f}`, { mat: em, base: edgeBase })
      e.walls.push(mesh)
      e.pickables.push(mesh)
      g.add(mesh, line)
    }
    // outer + cavity outlines keep the shell readable when walls are ghosted
    const shell = boxMesh(new THREE.Vector3(-t, -t, -t), new THREE.Vector3(cav.x + t, cav.y + t, cav.z + t), new THREE.MeshBasicMaterial())
    const so = edgesOf(shell, selection.type === 'enclosure' ? accent : '#6b7383', { opacity: selection.type === 'enclosure' ? 1 : 0.55 })
    shell.geometry.dispose(); (shell.material as THREE.Material).dispose()
    g.add(so.line)

    // components
    for (const c of project.components) {
      const p = new THREE.Vector3(mm(c.position_m.x), mm(c.position_m.y), mm(c.position_m.z))
      const s = new THREE.Vector3(mm(c.size_m.x), mm(c.size_m.y), mm(c.size_m.z))
      const res = resById.get(c.id)
      const color = showResults && res ? thermalColor(frac(res.case_temperature_k)) : KIND_FILL[c.kind] ?? KIND_FILL.generic
      const mat = new THREE.MeshLambertMaterial({ color, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 })
      const mesh = componentMesh(c, p, s, mat)
      const key = `component:${c.id}`
      const exceeded = showResults && res?.status === 'exceeded'
      const bad = overlapping.has(c.id)
      const isSel = selKey === key
      const edgeBase = isSel ? accent : bad || exceeded ? danger : showResults ? bg : KIND_STROKE[c.kind] ?? '#737b87'
      const { line, mat: em } = edgesOf(mesh, edgeBase)
      if (isSel) { em.depthTest = false; line.renderOrder = 5 }
      mesh.userData = { pick: { type: 'component', id: c.id } satisfies Pick }
      e.edges.set(key, { mat: em, base: edgeBase })
      e.pickables.push(mesh)
      g.add(mesh, line)
      if ((labelsOn || isSel) && !interiorHidden) {
        const value = showResults && res ? `${fmt(res.case_temperature_k - C0, 1)} °C${exceeded ? ' ⚠' : ''}` : c.power_w ? `${fmt(c.power_w, c.power_w < 10 ? 1 : 0)} W` : ''
        const lb = label(
          `<span class="font-medium text-fg">${esc(c.name)}</span>${value ? `<span class="ml-1.5 ${exceeded ? 'text-danger' : 'text-fg-muted'}">${value}</span>` : ''}`,
          `pointer-events-none whitespace-nowrap rounded-xs border ${isSel ? 'border-accent' : 'border-line'} bg-panel/90 px-1.5 py-px text-[11px] leading-4 tabular-nums`,
          // selected first, then the hottest (or most powerful) parts keep their label
          isSel ? 1e6 : exceeded ? 1e5 : showResults && res ? res.case_temperature_k : c.power_w,
        )
        lb.position.set(p.x, p.y, p.z + s.z)
        g.add(lb)
      }
    }

    // fans: a disc through the wall + inflow arrow
    for (const fan of project.fans) {
      const ax = FACE_AXIS[fan.face], hi = FACE_HIGH[fan.face]
      const pos = fan.position_m ? new THREE.Vector3(mm(fan.position_m.x), mm(fan.position_m.y), mm(fan.position_m.z)) : new THREE.Vector3(cav.x / 2, cav.y / 2, cav.z / 2)
      pos[ax] = hi ? cav[ax] + t / 2 : -t / 2
      const r = mm(fan.diameter_m) / 2
      const key = `fan:${fan.id}`
      const isSel = selKey === key
      const col = isSel ? accent : fan.enabled ? token('info') : '#6b7383'
      const geo = new THREE.CylinderGeometry(r, r, t + 1.2, 40, 1, false)
      const mat = new THREE.MeshLambertMaterial({ color: fan.enabled ? '#20324f' : '#2a2f38' })
      const mesh = new THREE.Mesh(geo, mat)
      mesh.position.copy(pos)
      if (ax === 'x') mesh.rotation.z = Math.PI / 2
      if (ax === 'z') mesh.rotation.x = Math.PI / 2
      const { line, mat: em } = edgesOf(mesh, col, { depthTest: interiorHidden })
      line.renderOrder = 4
      mesh.userData = { pick: { type: 'fan', id: fan.id } satisfies Pick }
      e.edges.set(key, { mat: em, base: col })
      e.pickables.push(mesh)
      g.add(mesh, line)
      if (fan.enabled && fan.operating_airflow_m3_s > 0 && !interiorHidden) {
        const dir = new THREE.Vector3(ax === 'x' ? 1 : 0, ax === 'y' ? 1 : 0, ax === 'z' ? 1 : 0).multiplyScalar(hi ? -1 : 1)
        const len = Math.min(30, cav[ax] * 0.6)
        const from = pos.clone().addScaledVector(dir, t / 2 + 1)
        const arrow = new THREE.ArrowHelper(dir, from, len, token('accent'), Math.min(7, len * 0.3), Math.min(4.5, len * 0.18))
        arrow.traverse((n) => { const m = (n as THREE.Mesh).material as THREE.Material | undefined; if (m) { m.depthTest = false; m.transparent = true } ; n.renderOrder = 6; n.raycast = () => {} })
        g.add(arrow)
      }
      if (labelsOn || isSel) {
        const lb = label(`<span class="${fan.enabled ? 'text-info' : 'text-fg-subtle'}">${esc(fan.name)}${fan.enabled ? '' : ' (off)'}</span>`,
          `pointer-events-none whitespace-nowrap rounded-xs border ${isSel ? 'border-accent' : 'border-line'} bg-panel/90 px-1.5 py-px text-[11px] leading-4`, isSel ? 1e6 : 50)
        const lp = pos.clone(); lp.z += ax === 'z' ? 0 : r
        lb.position.copy(lp)
        g.add(lb)
      }
    }

    // heat sinks: base plate + fins (component sinks inside, wall sinks outside the shell)
    const boxOf = (b: Box) => [new THREE.Vector3(mm(b.lo.x), mm(b.lo.y), mm(b.lo.z)), new THREE.Vector3(mm(b.hi.x), mm(b.hi.y), mm(b.hi.z))] as const
    for (const hs of project.heat_sinks) {
      const parts = sinkParts(hs, project)
      if (!parts) continue
      const internal = hs.mount.startsWith('component:')
      if (internal && interiorHidden) continue
      const key = `heatsink:${hs.id}`
      const isSel = selKey === key
      const r = results?.heat_sinks?.find((x) => x.id === hs.id)
      const color = showResults && r ? thermalColor(frac(r.base_temperature_k)) : '#59616e'
      const mat = new THREE.MeshLambertMaterial({ color, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 })
      const edgeBase = isSel ? accent : showResults ? bg : '#8a939e'
      const group = new THREE.Group()
      let firstEdge: THREE.LineBasicMaterial | null = null
      for (const b of [parts.base, ...parts.fins]) {
        const [lo, hi] = boxOf(b)
        const mesh = boxMesh(lo, hi, mat)
        mesh.userData = { pick: { type: 'heatsink', id: hs.id } satisfies Pick }
        e.pickables.push(mesh)
        const { line, mat: em } = edgesOf(mesh, edgeBase, { opacity: 0.9 })
        if (firstEdge) { line.material.dispose(); line.material = firstEdge } else firstEdge = em
        if (isSel) { line.renderOrder = 5 }
        group.add(mesh, line)
      }
      if (firstEdge) e.edges.set(key, { mat: firstEdge, base: edgeBase })
      g.add(group)
      if ((labelsOn && !internal) || isSel) {
        const bb = sinkBounds(hs, project)!
        const lb = label(`<span class="font-medium text-fg">${esc(hs.name)}</span>${showResults && r ? `<span class="ml-1.5 text-fg-muted">${fmt(r.base_temperature_k - C0, 1)} °C</span>` : ''}`,
          `pointer-events-none whitespace-nowrap rounded-xs border ${isSel ? 'border-accent' : 'border-line'} bg-panel/90 px-1.5 py-px text-[11px] leading-4 tabular-nums`, isSel ? 1e6 : 40)
        lb.position.set(mm(bb.lo.x), mm(bb.lo.y), mm(bb.hi.z))
        g.add(lb)
      }
    }

    // vent openings: a grille slab slightly proud of both wall surfaces
    for (const v of project.vents) {
      const b = ventBox(v, project)
      const [lo, hi] = boxOf(b)
      const ax = FACE_AXIS[v.face]
      lo[ax] -= 0.25; hi[ax] += 0.25
      const key = `vent:${v.id}`
      const isSel = selKey === key
      const mat = new THREE.MeshBasicMaterial({ color: token('bg'), polygonOffset: true, polygonOffsetFactor: -1, polygonOffsetUnits: -1 })
      const mesh = boxMesh(lo, hi, mat)
      mesh.userData = { pick: { type: 'vent', id: v.id } satisfies Pick }
      const col = isSel ? accent : token('info')
      const { line, mat: em } = edgesOf(mesh, col, { depthTest: interiorHidden })
      line.renderOrder = 4
      e.edges.set(key, { mat: em, base: col })
      e.pickables.push(mesh)
      g.add(mesh, line)
      // grille bars along the opening width
      const [u, w] = (['x', 'y', 'z'] as Ax[]).filter((k) => k !== ax)
      const wide = hi[u] - lo[u] >= hi[w] - lo[w] ? u : w
      const across = wide === u ? w : u
      const n = Math.max(2, Math.min(8, Math.round((hi[across] - lo[across]) / 2.5)))
      const pts: THREE.Vector3[] = []
      for (let i = 1; i < n; i++) {
        const a = new THREE.Vector3().copy(lo), c = new THREE.Vector3().copy(hi)
        const pos = lo[across] + ((hi[across] - lo[across]) * i) / n
        for (const side of [lo[ax], hi[ax]]) {
          a[across] = pos; c[across] = pos; a[ax] = side; c[ax] = side
          a[wide] = lo[wide]; c[wide] = hi[wide]
          pts.push(a.clone(), c.clone())
        }
      }
      const bars = new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(pts), new THREE.LineBasicMaterial({ color: col, transparent: true, opacity: 0.6 }))
      bars.raycast = () => {}
      g.add(bars)
      if (isSel || (labelsOn && !interiorHidden)) {
        const lb = label(`<span class="text-info">${esc(v.name)}</span>`, `pointer-events-none whitespace-nowrap rounded-xs border ${isSel ? 'border-accent' : 'border-line'} bg-panel/90 px-1.5 py-px text-[11px] leading-4`, isSel ? 1e6 : 30)
        lb.position.set((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, hi.z)
        g.add(lb)
      }
    }

    // thermal connections (overlay: visible through parts, hidden behind opaque walls)
    if (showLinks && !interiorHidden) {
      for (const cn of project.connections) {
        const pa = endpoint3(cn.a, cn.b, project, cav), pb = endpoint3(cn.b, cn.a, project, cav)
        if (!pa || !pb) continue
        const key = `connection:${cn.id}`
        const isSel = selKey === key
        const col = isSel ? accent : LINK
        const geo = new THREE.BufferGeometry().setFromPoints([pa, pb])
        const mat = new THREE.LineDashedMaterial({ color: col, dashSize: 2.5, gapSize: 1.8, depthTest: false, transparent: true, opacity: isSel ? 1 : 0.85 })
        const line = new THREE.Line(geo, mat)
        line.computeLineDistances()
        line.renderOrder = 7
        line.userData = { pick: { type: 'connection', id: cn.id } satisfies Pick, ends: [cn.a, cn.b] }
        e.pickables.push(line)
        g.add(line)
        for (const pt of [pa, pb]) {
          const dot = new THREE.Mesh(new THREE.SphereGeometry(1.1, 10, 8), new THREE.MeshBasicMaterial({ color: col, depthTest: false, transparent: true }))
          dot.position.copy(pt)
          dot.renderOrder = 7
          dot.raycast = () => {}
          g.add(dot)
        }
        if (cn.a === 'air' || cn.b === 'air') {
          const ap = cn.a === 'air' ? pa : pb
          const lb = label('<span style="color:#c9a0ff">air</span>', 'pointer-events-none text-[10px] pl-1', 0)
          lb.position.copy(ap)
          g.add(lb)
        }
      }
    }
    e.dirty = true
  }, [ready, project, cav, t, ext.x, ext.y, selection, showResults, results, tRange, resById, nodeT, overlapping, wallMode, labelsOn, showLinks])

  // hover highlight (edge colour only; selection/status colours keep priority)
  useEffect(() => {
    const e = eng.current
    if (!e) return
    const hk = pickKey(hover)
    const selKey = 'id' in selection && selection.type !== 'material' ? `${selection.type}:${selection.id}` : ''
    e.edges.forEach((v, k) => v.mat.color.set(k === hk && k !== selKey ? '#c4d3ea' : v.base))
    e.dirty = true
  }, [hover, selection, ready, project, showResults, wallMode, labelsOn, showLinks])

  // ---- pointer interaction ---------------------------------------------------------------------
  useEffect(() => {
    const e = eng.current
    const host = wrap.current
    if (!e || !host) return
    const canvas = e.renderer.domElement
    const ray = new THREE.Raycaster()
    ray.params.Line = { threshold: 1.6 }
    const ndc = new THREE.Vector2()

    const pickAt = (cx: number, cy: number): Pick | null => {
      const r = canvas.getBoundingClientRect()
      ndc.set(((cx - r.left) / r.width) * 2 - 1, -((cy - r.top) / r.height) * 2 + 1)
      ray.setFromCamera(ndc, e.camera)
      const hits = ray.intersectObjects(e.pickables.filter((o) => !o.userData.ghost), false)
      if (!hits.length) return null
      // Connections are drawn as an overlay, so they win over whatever they cross, except the parts
      // they connect (clicking/dragging a part always gets the part). Otherwise the nearest
      // fan/component wins; an opaque wall in front blocks everything behind it, and translucent
      // (x-ray) walls are only picked when nothing else is under the pointer.
      const hitParts = new Set(hits.map((h) => h.object.userData.pick as Pick).filter((p) => p.type === 'component').map((p) => `component:${p.id}`))
      for (const h of hits) {
        const p = h.object.userData.pick as Pick
        if (p.type !== 'connection') continue
        const ends = h.object.userData.ends as string[]
        if (!ends.some((r) => hitParts.has(r))) return p
      }
      const picks = hits.map((h) => h.object.userData.pick as Pick).filter((p) => p.type !== 'connection')
      const opaque = latest.current.wallMode !== 'xray'
      for (const p of picks) {
        if (p.type !== 'wall') return p
        if (opaque) return p
      }
      return picks.find((p) => p.type === 'wall') ?? null
    }

    let down: { x: number; y: number; pick: Pick | null; id: number } | null = null
    let drag: { orig: Component; plane: THREE.Plane; start: THREE.Vector3; begun: boolean } | null = null
    let hoverRaf = 0

    const planeHit = (cx: number, cy: number, plane: THREE.Plane) => {
      const r = canvas.getBoundingClientRect()
      ndc.set(((cx - r.left) / r.width) * 2 - 1, -((cy - r.top) / r.height) * 2 + 1)
      ray.setFromCamera(ndc, e.camera)
      if (Math.abs(ray.ray.direction.z) < 0.12) return null // near-horizontal view: XY drag is ill-conditioned
      return ray.ray.intersectPlane(plane, new THREE.Vector3())
    }

    const onDown = (ev: PointerEvent) => {
      if (ev.button !== 0) return
      const pick = pickAt(ev.clientX, ev.clientY)
      down = { x: ev.clientX, y: ev.clientY, pick, id: ev.pointerId }
      if (pick?.type === 'component' && !ev.altKey) {
        const c = latest.current.project.components.find((x) => x.id === pick.id)
        if (!c) return
        const plane = new THREE.Plane(new THREE.Vector3(0, 0, 1), -mm(c.position_m.z + c.size_m.z))
        const start = planeHit(ev.clientX, ev.clientY, plane)
        if (!start) return
        e.controls.enabled = false
        drag = { orig: structuredClone(c), plane, start, begun: false }
        canvas.setPointerCapture(ev.pointerId)
      }
    }

    const onMove = (ev: PointerEvent) => {
      if (drag && down) {
        if (!drag.begun && Math.hypot(ev.clientX - down.x, ev.clientY - down.y) < 3) return
        const hit = planeHit(ev.clientX, ev.clientY, drag.plane)
        if (!hit) return
        const st = useWS.getState()
        if (!drag.begun) { drag.begun = true; st.beginGesture(); st.select({ type: 'component', id: drag.orig.id }); setDragging(true) }
        const { cav: cv, snap: sn } = latest.current
        const o = drag.orig
        const sx = mm(o.size_m.x), sy = mm(o.size_m.y)
        const q = (v: number) => (sn && !ev.shiftKey ? Math.round(v) : v)
        const nx = Math.min(Math.max(0, q(mm(o.position_m.x) + hit.x - drag.start.x)), cv.x - sx)
        const ny = Math.min(Math.max(0, q(mm(o.position_m.y) + hit.y - drag.start.y)), cv.y - sy)
        st.update((doc) => {
          const c = doc.components.find((x) => x.id === o.id)
          if (!c) return
          c.position_m.x = +(nx / 1000).toFixed(7)
          c.position_m.y = +(ny / 1000).toFixed(7)
        }, { history: false })
        return
      }
      if (ev.buttons) return
      cancelAnimationFrame(hoverRaf)
      hoverRaf = requestAnimationFrame(() => {
        const p = pickAt(ev.clientX, ev.clientY)
        setHover((h) => (pickKey(h) === pickKey(p) ? h : p))
      })
    }

    const onUp = (ev: PointerEvent) => {
      const wasDrag = drag?.begun
      if (drag) { try { canvas.releasePointerCapture(ev.pointerId) } catch { /* not captured */ } }
      drag = null
      e.controls.enabled = true
      setDragging(false)
      if (down && !wasDrag && ev.button === 0 && Math.hypot(ev.clientX - down.x, ev.clientY - down.y) < 4) {
        const p = down.pick
        const sel = useWS.getState().select
        if (!p) sel({ type: 'none' })
        else if (p.type === 'wall') sel({ type: 'enclosure' })
        else sel({ type: p.type, id: p.id })
      }
      down = null
    }
    const onLeave = () => { cancelAnimationFrame(hoverRaf); setHover(null) }

    host.addEventListener('pointerdown', onDown, { capture: true })
    host.addEventListener('pointermove', onMove)
    host.addEventListener('pointerup', onUp)
    host.addEventListener('pointercancel', onUp)
    host.addEventListener('pointerleave', onLeave)
    return () => {
      cancelAnimationFrame(hoverRaf)
      host.removeEventListener('pointerdown', onDown, { capture: true })
      host.removeEventListener('pointermove', onMove)
      host.removeEventListener('pointerup', onUp)
      host.removeEventListener('pointercancel', onUp)
      host.removeEventListener('pointerleave', onLeave)
    }
  }, [ready])

  // ---- keyboard ---------------------------------------------------------------------------------
  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      const el = ev.target as HTMLElement
      if (el?.tagName === 'INPUT' || el?.tagName === 'TEXTAREA' || el?.tagName === 'SELECT' || el?.isContentEditable) return
      if (!wrap.current?.isConnected || ev.ctrlKey || ev.metaKey) return
      const st = useWS.getState()
      if (ev.key === 'f') { fit(); return }
      if (ev.key === '1') { st.setCanvasView('top'); return }
      if (ev.key === '2') { st.setCanvasView('front'); return }
      if (ev.key === '3') { st.setCanvasView('side'); return }
      const e = eng.current
      if (!e) return
      const sel = st.selection
      if (sel.type === 'component') {
        const step = ev.shiftKey ? 10 : 1
        const d: Record<string, [number, number, number]> = {
          ArrowLeft: [-step, 0, 0], ArrowRight: [step, 0, 0], ArrowUp: [0, step, 0], ArrowDown: [0, -step, 0], PageUp: [0, 0, step], PageDown: [0, 0, -step],
        }
        const v = d[ev.key]
        if (!v) return
        ev.preventDefault()
        const cv = latest.current.cav
        st.update((doc) => {
          const c = doc.components.find((x) => x.id === sel.id)
          if (!c) return
          ;(['x', 'y', 'z'] as Ax[]).forEach((k, i) => {
            if (!v[i]) return
            c.position_m[k] = Math.min(Math.max(0, mm(c.position_m[k]) + v[i]), cv[k] - mm(c.size_m[k])) / 1000
          })
        })
        return
      }
      // no selection: arrows orbit the camera (15° steps)
      const rot: Record<string, [number, number]> = { ArrowLeft: [1, 0], ArrowRight: [-1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }
      const r = rot[ev.key]
      if (!r) return
      ev.preventDefault()
      const off = e.camera.position.clone().sub(e.controls.target)
      const sph = new THREE.Spherical().setFromCartesianCoords(off.x, off.z, -off.y) // y-up spherical on a z-up scene
      sph.theta += r[0] * THREE.MathUtils.degToRad(15)
      sph.phi = THREE.MathUtils.clamp(sph.phi - r[1] * THREE.MathUtils.degToRad(15), 0.05, Math.PI - 0.05)
      const c = new THREE.Vector3().setFromSpherical(sph)
      e.camera.position.copy(e.controls.target).add(new THREE.Vector3(c.x, -c.z, c.y))
      e.controls.update()
      e.dirty = true
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [fit])

  // ---- UI -----------------------------------------------------------------------------------------
  const tooltip = (() => {
    if (!hover || dragging) return null
    if (hover.type === 'component') {
      const c = project.components.find((x) => x.id === hover.id)
      if (!c) return null
      const r = resById.get(c.id)
      return <><span className="font-medium text-fg">{c.name}</span>
        <span className="ml-2 text-fg-muted">{fmt(c.power_w, 2)} W · {fmt(mm(c.size_m.x), 1)}×{fmt(mm(c.size_m.y), 1)}×{fmt(mm(c.size_m.z), 1)} mm · z {fmt(mm(c.position_m.z), 1)} mm</span>
        {r && showResults && <span className="ml-2 text-fg">case {fmt(r.case_temperature_k - C0, 1)} °C{r.junction_temperature_k ? ` · junction ${fmt(r.junction_temperature_k - C0, 1)} °C` : ''}</span>}</>
    }
    if (hover.type === 'wall') {
      const fb = project.enclosure.faces[hover.face]
      const tin = nodeT.get(`wall:${hover.face}:in`), tout = nodeT.get(`wall:${hover.face}:out`)
      const bc = fb.type === 'ambient' ? 'ambient' : fb.type === 'adiabatic' ? 'adiabatic' : `fixed ${fmt((fb.temperature_k ?? 0) - C0, 1)} °C`
      return <><span className="font-medium text-fg">{hover.face[0].toUpperCase() + hover.face.slice(1)} wall</span><span className={`ml-2 ${fb.type === 'ambient' ? 'text-fg-muted' : 'text-warn'}`}>{bc}</span>
        {showResults && tin !== undefined && tout !== undefined && <span className="ml-2 text-fg">inner {fmt(tin - C0, 1)} °C · outer {fmt(tout - C0, 1)} °C</span>}</>
    }
    if (hover.type === 'heatsink') {
      const h = project.heat_sinks.find((x) => x.id === hover.id)
      if (!h) return null
      const r = results?.heat_sinks?.find((x) => x.id === h.id)
      return <><span className="font-medium text-fg">{h.name}</span><span className="ml-2 text-fg-muted">{h.fin_count} fins × {fmt(mm(h.fin_height_m), 0)} mm · {h.mount.startsWith('wall:') ? `${h.mount.slice(5)} wall` : 'on component'}</span>
        {r && showResults && <span className="ml-2 text-fg">base {fmt(r.base_temperature_k - C0, 1)} °C · {fmt(r.heat_w, 2)} W</span>}</>
    }
    if (hover.type === 'vent') {
      const v = project.vents.find((x) => x.id === hover.id)
      if (!v) return null
      return <><span className="font-medium text-fg">{v.name}</span><span className="ml-2 text-fg-muted">{v.face} face · {fmt(mm(v.width_m), 0)}×{fmt(mm(v.height_m), 0)} mm · Cd·φ·A {fmt(ventEffectiveArea(v) * 1e6, 0)} mm²</span></>
    }
    if (hover.type === 'fan') {
      const f = project.fans.find((x) => x.id === hover.id)
      if (!f) return null
      return <><span className="font-medium text-fg">{f.name}</span><span className="ml-2 text-fg-muted">{f.enabled ? `${fmt(f.operating_airflow_m3_s / CFM_M3S, 2)} CFM operating · ${f.face} face` : 'off'}</span></>
    }
    const cn = project.connections.find((x) => x.id === hover.id)
    return cn ? <><span className="font-medium text-fg">{cn.name}</span><span className="ml-2 text-fg-muted">thermal connection</span></> : null
  })()

  if (glError) {
    return (
      <div className="relative h-full bg-bg">
        <div className="absolute left-7 top-7 z-10 rounded-sm border border-line bg-panel/95 p-1"><ViewSwitch /></div>
        <Empty title="3D view unavailable">
          <p>{glError}</p>
          <div className="mt-3 flex justify-center gap-2">
            <Button onClick={() => { setGlError(null); setAttempt((n) => n + 1) }}>Try again</Button>
            <Button variant="ghost" onClick={() => useWS.getState().setCanvasView('top')}>Use 2D views</Button>
          </div>
        </Empty>
      </div>
    )
  }

  const legendNote = wallMode === 'cutaway'
    ? 'Lumped values — one colour per component and per wall face (walls show their inner surface). No spatial field is implied.'
    : 'Lumped values — one colour per component and per wall face (walls show their outer surface). No spatial field is implied.'

  return (
    <div ref={wrap} className="@container relative h-full w-full overflow-hidden bg-bg select-none" role="application" aria-roledescription="3D viewport"
      aria-label="3D view of the enclosure. Drag to orbit, right-drag to pan, scroll to zoom. Drag a component to move it in X and Y. With a component selected, arrow keys move it in X/Y and Page Up/Down in Z; otherwise arrow keys orbit the view."
      style={{ cursor: dragging ? 'grabbing' : hover?.type === 'component' ? 'move' : hover ? 'pointer' : 'default' }}>
      {/* toolbar */}
      <div className="absolute left-7 top-7 z-10 flex max-w-[calc(100%-40px)] flex-wrap items-center gap-1 rounded-sm border border-line bg-panel/95 p-1 backdrop-blur-[2px]">
        <ViewSwitch />
        <span className="mx-1 h-4 w-px bg-line" />
        <Segmented<WallMode> ariaLabel="Wall display" size="sm" value={wallMode} onChange={(v) => { setWallMode(v); if (eng.current) eng.current.dirty = true }}
          options={[{ value: 'cutaway', label: 'Cutaway', title: 'Hide the walls between the camera and the cavity' }, { value: 'xray', label: 'X-ray', title: 'Translucent walls' }, { value: 'solid', label: 'Solid', title: 'Opaque walls (outer surface)' }]} />
        <span className="mx-1 h-4 w-px bg-line" />
        <IconButton label="Show labels" active={labelsOn} onClick={() => setLabelsOn(!labelsOn)}><Icon.Tag size={14} /></IconButton>
        <IconButton label="Show thermal connections" active={showLinks} onClick={() => setShowLinks(!showLinks)}><Icon.Link size={14} /></IconButton>
        <IconButton label="Snap moves to 1 mm" active={snap} onClick={() => setSnap(!snap)}><Icon.Magnet size={14} /></IconButton>
        <IconButton label="Reset view (F)" onClick={() => fit()}><Icon.Fit size={14} /></IconButton>
        {!resultsMode && results && (
          <>
            <span className="mx-1 h-4 w-px bg-line" />
            <IconButton label={showResultsPref ? 'Hide temperature colouring' : 'Show temperature colouring'} active={showResultsPref} onClick={() => setShowResults(!showResultsPref)}><Icon.Thermo size={14} /></IconButton>
          </>
        )}
      </div>

      {tooltip && <div className="pointer-events-none absolute right-3 top-7 z-10 max-w-[60%] rounded-sm border border-line bg-raised px-2.5 py-1.5 text-xs shadow-lg">{tooltip}</div>}

      {showResults && tRange && <Legend lo={tRange.lo} hi={tRange.hi} stale={stale} title="Temperature" note={legendNote} />}

      <p className={`pointer-events-none absolute bottom-3 left-3 z-10 hidden truncate text-[11px] text-fg-subtle @2xl:block ${showResults && tRange ? 'max-w-[calc(100%-268px)]' : 'max-w-[calc(100%-24px)]'}`}>
        Drag to orbit · right-drag to pan · scroll to zoom · drag a part to move it in X/Y{snap ? ' (1 mm snap, Shift for free)' : ''} · Alt-drag a part to orbit
      </p>
    </div>
  )
}

function endpoint3(ref: string, other: string, project: Project, cav: Record<Ax, number>): THREE.Vector3 | null {
  const centre = (r: string): THREE.Vector3 | null => {
    if (r.startsWith('component:')) {
      const c = project.components.find((x) => `component:${x.id}` === r)
      if (!c) return null
      return new THREE.Vector3(mm(c.position_m.x + c.size_m.x / 2), mm(c.position_m.y + c.size_m.y / 2), mm(c.position_m.z + c.size_m.z / 2))
    }
    if (r === 'air') return new THREE.Vector3(cav.x * 0.5, cav.y * 0.5, cav.z * 0.85)
    if (r.startsWith('heatsink:')) {
      const h = project.heat_sinks.find((x) => `heatsink:${x.id}` === r)
      const b = h ? sinkBounds(h, project) : null
      return b ? new THREE.Vector3(mm(b.lo.x + b.hi.x) / 2, mm(b.lo.y + b.hi.y) / 2, mm(b.lo.z + b.hi.z) / 2) : null
    }
    return null
  }
  if (ref.startsWith('wall:')) {
    const f = ref.slice(5) as FaceName
    const ax = FACE_AXIS[f]
    const o = centre(other) ?? new THREE.Vector3(cav.x / 2, cav.y / 2, cav.z / 2)
    o[ax] = FACE_HIGH[f] ? cav[ax] : 0
    return o
  }
  return centre(ref)
}
