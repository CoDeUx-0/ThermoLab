import { useEffect, useRef, useState } from 'react'
import { useWS, type Mode } from '../store/workspace'
import { api } from '../api/client'
import { Button, Icon, IconButton, Segmented, Spinner } from './ui'

export function Logo() {
  return (
    <span className="flex items-center gap-2">
      <svg width="18" height="18" viewBox="0 0 32 32" aria-hidden><rect x="5" y="5" width="22" height="22" rx="1.5" fill="none" stroke="#5b9bff" strokeWidth="2.5" /><rect x="11" y="11" width="10" height="10" fill="#ef7d3c" /></svg>
      <span className="text-sm font-semibold tracking-tight text-fg">ThermoLab</span>
    </span>
  )
}

function SaveStatus() {
  const s = useWS((x) => x.saveState)
  const err = useWS((x) => x.saveError)
  const save = useWS((x) => x.save)
  if (s === 'saving') return <span className="flex items-center gap-1.5 text-xs text-fg-muted" role="status"><Spinner size={10} />Saving…</span>
  if (s === 'error') return <button onClick={save} className="flex items-center gap-1.5 text-xs text-danger hover:underline" title={err ?? ''} role="status"><Icon.Error size={12} />Save failed — retry</button>
  if (s === 'dirty') return <span className="text-xs text-fg-muted" role="status">Unsaved changes</span>
  return <span className="flex items-center gap-1 text-xs text-fg-subtle" role="status"><Icon.Check size={12} />Saved</span>
}

function ProjectName() {
  const name = useWS((s) => s.project!.name)
  const id = useWS((s) => s.project!.id)
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(name)
  const ref = useRef<HTMLInputElement>(null)
  useEffect(() => { if (editing) ref.current?.select() }, [editing])
  const commit = async () => {
    setEditing(false)
    const v = text.trim()
    if (!v || v === name) { setText(name); return }
    useWS.setState((s) => ({ project: s.project ? { ...s.project, name: v } : s.project }))
    await api.patchProject(id, { name: v }).catch(() => undefined)
  }
  if (editing) {
    return <input ref={ref} value={text} onChange={(e) => setText(e.target.value)} onBlur={commit} aria-label="Project name"
      onKeyDown={(e) => { if (e.key === 'Enter') commit(); if (e.key === 'Escape') { setText(name); setEditing(false) } }}
      className="h-7 w-72 rounded-xs border border-accent bg-panel-2 px-2 text-sm text-fg outline-none" style={{ outline: 'none' }} />
  }
  return (
    <button onClick={() => { setText(name); setEditing(true) }} title="Rename project"
      className="h-7 max-w-[160px] xl:max-w-[340px] truncate rounded-xs px-2 text-sm font-medium text-fg hover:bg-panel-2">{name}</button>
  )
}

function download(name: string, data: unknown) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = name
  a.click()
  URL.revokeObjectURL(a.href)
}

export function TopBar() {
  const p = useWS((s) => s.project)!
  const mode = useWS((s) => s.mode)
  const setMode = useWS((s) => s.setMode)
  const undo = useWS((s) => s.undo)
  const redo = useWS((s) => s.redo)
  const canUndo = useWS((s) => s.past.length > 0)
  const canRedo = useWS((s) => s.future.length > 0)
  const run = useWS((s) => s.run)
  const running = useWS((s) => s.running)
  const steady = useWS((s) => s.steady)
  const transient = useWS((s) => s.transient)
  const spatial = useWS((s) => s.spatial)
  const base = p.name.replace(/[^\w-]+/g, '_')
  const reportOk = steady?.result.status === 'converged'

  return (
    <header className="relative flex h-11 shrink-0 items-center gap-2 border-b border-line bg-panel px-2">
      <a href="#/" className="flex h-7 items-center gap-1.5 rounded-xs px-1.5 hover:bg-panel-2" title="All projects"><Icon.Back size={12} /><Logo /></a>
      <span className="h-4 w-px bg-line" />
      <ProjectName />
      {p.illustrative && <span className="rounded-xs bg-[#33291a] px-1.5 py-0.5 text-[11px] font-medium text-warn" title="All inputs are illustrative engineering assumptions, not measured data">Illustrative inputs</span>}
      <SaveStatus />
      <div className="ml-2 flex items-center">
        <IconButton label="Undo (Ctrl Z)" disabled={!canUndo} onClick={undo}><Icon.Undo size={14} /></IconButton>
        <IconButton label="Redo (Ctrl Shift Z)" disabled={!canRedo} onClick={redo}><Icon.Redo size={14} /></IconButton>
      </div>
      <div className="ml-3 2xl:absolute 2xl:left-1/2 2xl:ml-0 2xl:-translate-x-1/2">
        <Segmented<Mode> ariaLabel="Workspace mode" value={mode} onChange={setMode}
          options={[{ value: 'design', label: 'Design' }, { value: 'simulate', label: 'Simulate' }, { value: 'analyze', label: 'Analyze' }]} />
      </div>
      <div className="ml-auto flex items-center gap-1.5">
        <Button variant="ghost" icon={<Icon.Export size={13} />} onClick={() => download(`${base}.thermolab.json`, p)} title="Download the project document (JSON)" aria-label="Export project JSON"><span className="hidden 2xl:inline">Project</span></Button>
        <Button variant="ghost" icon={<Icon.Export size={13} />} onClick={() => download(`${base}.results.json`, { steady, transient, spatial })} disabled={!steady} title="Download the latest results (JSON)" aria-label="Export results JSON"><span className="hidden 2xl:inline">Results</span></Button>
        <Button variant="ghost" icon={<Icon.Report size={13} />} disabled={!reportOk}
          title={reportOk ? 'Open the engineering report (print to PDF)' : 'Run a successful steady analysis first'}
          aria-label="Open engineering report" onClick={() => {
            const tid = transient?.result.status === 'converged' ? transient.id : undefined
            const field = spatial?.result.status === 'converged' ? spatial : null
            const transientField = !!tid && field?.result.analysis === 'transient' && field.base_run_id === tid
            window.open(api.reportUrl(p.id, steady!.id, tid,
              field && field.result.analysis !== 'transient' && field.base_run_id === steady!.id ? field.id : undefined,
              transientField ? field!.id : undefined), '_blank')
          }}><span className="hidden 2xl:inline">Report</span></Button>
        <span className="h-4 w-px bg-line" />
        <Button icon={<Icon.Wave size={12} />} loading={running === 'transient'} disabled={!!running} onClick={() => run('transient')} title="Run transient analysis" aria-label="Run transient analysis"><span className="hidden 2xl:inline">Transient</span></Button>
        <Button variant="primary" icon={<Icon.Play size={12} />} loading={running === 'steady'} disabled={!!running} onClick={() => run('steady')} title="Run steady state (Ctrl Enter)">Run steady</Button>
      </div>
    </header>
  )
}
