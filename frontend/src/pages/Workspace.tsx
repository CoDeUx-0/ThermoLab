import { useEffect, useRef, useState } from 'react'
import { useWS } from '../store/workspace'
import { TopBar } from '../components/TopBar'
import { Sidebar } from '../components/Sidebar'
import { Inspector, deleteComponent, duplicateComponent } from '../components/Inspector'
import { deleteHeatSink } from '../components/CoolingInspectors'
import { CanvasHost } from '../components/CanvasHost'
import { BottomPanel } from '../components/BottomPanel'
import { SimulateView } from '../components/SimulateView'
import { AnalyzeView } from '../components/AnalyzeView'
import { Button, Empty, Icon, Spinner } from '../components/ui'

function Splitter({ dir, value, onChange, min, max, label, invert = false }: {
  dir: 'x' | 'y'; value: number; onChange: (v: number) => void; min: number; max: number; label: string; invert?: boolean
}) {
  const start = useRef<{ p: number; v: number } | null>(null)
  return (
    <div
      role="separator" aria-orientation={dir === 'x' ? 'vertical' : 'horizontal'} aria-label={label}
      aria-valuenow={Math.round(value)} aria-valuemin={min} aria-valuemax={max} tabIndex={0}
      className={`group relative z-20 shrink-0 bg-line ${dir === 'x' ? 'w-px cursor-col-resize' : 'h-px cursor-row-resize'}`}
      onPointerDown={(e) => { start.current = { p: dir === 'x' ? e.clientX : e.clientY, v: value }; (e.target as Element).setPointerCapture(e.pointerId) }}
      onPointerMove={(e) => {
        if (!start.current) return
        const d = (dir === 'x' ? e.clientX : e.clientY) - start.current.p
        onChange(Math.min(max, Math.max(min, start.current.v + (invert ? -d : d))))
      }}
      onPointerUp={() => { start.current = null }}
      onKeyDown={(e) => {
        const step = e.shiftKey ? 40 : 10
        const inc = dir === 'x' ? (e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0) : (e.key === 'ArrowDown' ? 1 : e.key === 'ArrowUp' ? -1 : 0)
        if (inc) { e.preventDefault(); onChange(Math.min(max, Math.max(min, value + (invert ? -inc : inc) * step))) }
      }}
    >
      <span className={`absolute ${dir === 'x' ? '-left-1 -right-1 inset-y-0' : '-top-1 -bottom-1 inset-x-0'} group-hover:bg-accent/40 group-focus-visible:bg-accent/60`} />
    </div>
  )
}

export function Workspace({ id, initialMode }: { id: string; initialMode?: 'design' | 'simulate' | 'analyze' }) {
  const project = useWS((s) => s.project)
  const loadError = useWS((s) => s.loadError)
  const open = useWS((s) => s.open)
  const mode = useWS((s) => s.mode)
  const revision = useWS((s) => s.revision)
  const saveState = useWS((s) => s.saveState)
  const [left, setLeft] = useState(264)
  const [right, setRight] = useState(320)
  const [bottom, setBottom] = useState(220)
  const [bottomOpen, setBottomOpen] = useState(true)

  useEffect(() => { open(id); useWS.getState().setMode(initialMode ?? 'design') }, [id, open, initialMode])

  // autosave (debounced)
  useEffect(() => {
    if (saveState !== 'dirty') return
    const h = setTimeout(() => useWS.getState().save(), 800)
    return () => clearTimeout(h)
  }, [revision, saveState])

  // warn before leaving with unsaved edits
  useEffect(() => {
    const h = (e: BeforeUnloadEvent) => { if (useWS.getState().saveState !== 'saved') e.preventDefault() }
    window.addEventListener('beforeunload', h)
    return () => window.removeEventListener('beforeunload', h)
  }, [])

  // global shortcuts
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const s = useWS.getState()
      const el = e.target as HTMLElement
      const typing = el?.tagName === 'INPUT' || el?.tagName === 'TEXTAREA' || el?.tagName === 'SELECT'
      const mod = e.ctrlKey || e.metaKey
      if (mod && e.key.toLowerCase() === 's') { e.preventDefault(); s.save(); return }
      if (mod && e.key === 'Enter') { e.preventDefault(); (document.activeElement as HTMLElement)?.blur?.(); setTimeout(() => s.run('steady'), 0); return }
      if (typing) return
      if (mod && e.key.toLowerCase() === 'z' && !e.shiftKey) { e.preventDefault(); s.undo(); return }
      if (mod && (e.key.toLowerCase() === 'y' || (e.key.toLowerCase() === 'z' && e.shiftKey))) { e.preventDefault(); s.redo(); return }
      if (e.key === 'Escape') { s.select({ type: 'none' }); return }
      if (s.selection.type === 'component') {
        const cid = s.selection.id
        if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); deleteComponent(cid); s.select({ type: 'none' }); return }
        if (mod && e.key.toLowerCase() === 'd') { e.preventDefault(); duplicateComponent(cid) }
      }
      if ((e.key === 'Delete' || e.key === 'Backspace') && (s.selection.type === 'heatsink' || s.selection.type === 'vent')) {
        e.preventDefault()
        const { type, id } = s.selection
        if (type === 'heatsink') deleteHeatSink(id)
        else s.update((d) => { d.vents = d.vents.filter((v) => v.id !== id) })
        s.select({ type: 'none' })
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  if (loadError) return <div className="h-full"><Empty title="Could not open this project"><p>{loadError}</p><a href="#/" className="mt-3 inline-block text-accent hover:underline">Back to projects</a></Empty></div>
  if (!project) return <div className="flex h-full items-center justify-center gap-2 text-sm text-fg-muted"><Spinner />Loading project…</div>

  const center = mode === 'design' ? <CanvasHost /> : mode === 'simulate' ? <SimulateView /> : <AnalyzeView />

  return (
    <div className="flex h-full flex-col">
      <TopBar />
      <div className="flex min-h-0 flex-1">
        <div style={{ width: left }} className="shrink-0 min-w-0"><Sidebar /></div>
        <Splitter dir="x" value={left} onChange={setLeft} min={200} max={420} label="Resize left sidebar" />
        <main className="flex min-w-0 flex-1 flex-col">
          <div className="min-h-0 flex-1">{center}</div>
          {bottomOpen ? (
            <>
              <Splitter dir="y" value={bottom} onChange={setBottom} min={100} max={520} label="Resize bottom panel" invert />
              <div style={{ height: bottom }} className="shrink-0"><BottomPanel onCollapse={() => setBottomOpen(false)} /></div>
            </>
          ) : (
            <div className="flex h-7 shrink-0 items-center border-t border-line bg-panel px-2">
              <Button size="sm" variant="ghost" icon={<Icon.Panel size={12} />} onClick={() => setBottomOpen(true)}>Messages · calculations · nodes</Button>
            </div>
          )}
        </main>
        <Splitter dir="x" value={right} onChange={setRight} min={260} max={480} label="Resize inspector" invert />
        <div style={{ width: right }} className="shrink-0 min-w-0"><Inspector /></div>
      </div>
    </div>
  )
}
