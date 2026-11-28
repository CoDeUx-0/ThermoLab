import { useCallback, useEffect, useState } from 'react'
import { api } from '../api/client'
import type { ProjectSummary } from '../types/project'
import { C0, fmt, timeAgo } from '../lib/units'
import { Button, Empty, Icon, Spinner, Toggle } from '../components/ui'
import { Logo } from '../components/TopBar'

const KIND_FILL: Record<string, string> = { pcb: '#1f3b33', cpu: '#3a4252', gpu: '#3a4252', vrm: '#4a4030', transistor: '#4a3434', battery: '#33394f', heatsink: '#3c434c', generic: '#363b44' }

function Thumb({ t }: { t: ProjectSummary['thumbnail'] }) {
  const W = t.enclosure.x, H = t.enclosure.y
  const comps = [...t.components].sort((a, b) => a.z - b.z)
  return (
    <svg viewBox={`${-W * 0.06} ${-H * 0.06} ${W * 1.12} ${H * 1.12}`} className="h-full w-full" aria-hidden preserveAspectRatio="xMidYMid meet">
      <rect x={0} y={0} width={W} height={H} fill="#101318" stroke="#4a515e" strokeWidth={W / 200} />
      <rect x={t.wall_m} y={t.wall_m} width={W - 2 * t.wall_m} height={H - 2 * t.wall_m} fill="none" stroke="#2a2f39" strokeWidth={W / 300} />
      {comps.map((c, i) => (
        <rect key={i} x={t.wall_m + c.x} y={H - t.wall_m - c.y - c.sy} width={c.sx} height={c.sy} fill={KIND_FILL[c.kind] ?? '#363b44'} stroke="#6b7383" strokeWidth={W / 400} />
      ))}
    </svg>
  )
}

function Card({ p, onChanged }: { p: ProjectSummary; onChanged: () => void }) {
  const [renaming, setRenaming] = useState(false)
  const [name, setName] = useState(p.name)
  const [busy, setBusy] = useState<string | null>(null)
  const act = async (k: string, fn: () => Promise<unknown>) => { setBusy(k); try { await fn(); onChanged() } finally { setBusy(null) } }
  const ls = p.last_steady
  return (
    <li className={`group flex flex-col rounded-sm border border-line bg-panel transition-colors hover:border-line-strong ${p.archived ? 'opacity-60' : ''}`}>
      <a href={`#/p/${p.id}`} className="block aspect-[16/9] border-b border-line bg-bg p-3" aria-label={`Open ${p.name}`}><Thumb t={p.thumbnail} /></a>
      <div className="flex flex-1 flex-col gap-1 p-3">
        {renaming ? (
          <input autoFocus value={name} onChange={(e) => setName(e.target.value)} aria-label="Project name"
            onBlur={() => { setRenaming(false); if (name.trim() && name !== p.name) act('rename', () => api.patchProject(p.id, { name: name.trim() })); else setName(p.name) }}
            onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); if (e.key === 'Escape') { setName(p.name); setRenaming(false) } }}
            className="h-7 rounded-xs border border-accent bg-panel-2 px-2 text-sm outline-none" style={{ outline: 'none' }} />
        ) : (
          <a href={`#/p/${p.id}`} className="truncate text-sm font-medium text-fg hover:text-accent">{p.name}</a>
        )}
        <div className="flex flex-wrap gap-x-3 text-xs text-fg-muted">
          <span>{p.component_count} components</span><span>{fmt(p.total_power_w, 1)} W</span><span>edited {timeAgo(p.updated_at)}</span>
        </div>
        <div className="text-xs">
          {!ls ? <span className="text-fg-subtle">Not yet simulated</span>
            : ls.status !== 'converged' ? <span className="text-danger">Last run failed</span>
            : <span className={ls.stale ? 'text-fg-subtle' : 'text-fg'}>Max component {fmt((ls.max_component_temperature_k ?? C0) - C0, 1)} °C{ls.stale ? ' · out of date' : ''}</span>}
          {p.illustrative && <span className="ml-2 text-warn">illustrative</span>}
          {p.archived && <span className="ml-2 text-fg-muted">archived</span>}
        </div>
        <div className="mt-auto flex gap-1 pt-2">
          <Button size="sm" variant="ghost" onClick={() => setRenaming(true)}>Rename</Button>
          <Button size="sm" variant="ghost" icon={<Icon.Copy size={12} />} loading={busy === 'dup'} onClick={() => act('dup', () => api.duplicateProject(p.id))}>Duplicate</Button>
          <Button size="sm" variant="ghost" icon={<Icon.Archive size={12} />} loading={busy === 'arch'} onClick={() => act('arch', () => api.patchProject(p.id, { archived: !p.archived }))}>{p.archived ? 'Restore' : 'Archive'}</Button>
        </div>
      </div>
    </li>
  )
}

export function Projects() {
  const [list, setList] = useState<ProjectSummary[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [q, setQ] = useState('')
  const [archived, setArchived] = useState(false)
  const [creating, setCreating] = useState<null | 'blank' | 'demo' | 'demo_advanced'>(null)

  const load = useCallback(async () => {
    try { setList(await api.listProjects(archived, q)); setError(null) } catch (e) { setError(e instanceof Error ? e.message : String(e)) }
  }, [archived, q])
  useEffect(() => { const h = setTimeout(load, q ? 200 : 0); return () => clearTimeout(h) }, [load, q])

  const create = async (template: 'blank' | 'demo' | 'demo_advanced') => {
    setCreating(template)
    try {
      const p = await api.createProject('Untitled enclosure', template)
      location.hash = `#/p/${p.id}`
    } catch (e) { setError(e instanceof Error ? e.message : String(e)) } finally { setCreating(null) }
  }

  return (
    <div className="flex h-full flex-col">
      <header className="flex h-11 shrink-0 items-center gap-3 border-b border-line bg-panel px-4">
        <Logo />
        <span className="text-xs text-fg-subtle">Thermal design &amp; simulation</span>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-[1200px] px-6 py-6">
          <div className="mb-5 flex flex-wrap items-center gap-3">
            <h1 className="mr-auto text-base font-semibold text-fg">Projects</h1>
            <label className="flex h-7 w-64 items-center gap-1.5 rounded-xs border border-line-strong bg-panel-2 px-2 focus-within:border-accent">
              <Icon.Search size={13} />
              <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search projects" aria-label="Search projects"
                className="min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-fg-subtle" style={{ outline: 'none' }} />
            </label>
            <Toggle label="Show archived" checked={archived} onChange={setArchived} />
            <Button icon={<Icon.Box size={13} />} loading={creating === 'demo'} disabled={!!creating} onClick={() => create('demo')}
              title="Aluminium box with a CPU, regulator, power transistor and a fixed-flow fan">Basic demo</Button>
            <Button icon={<Icon.Sink size={13} />} loading={creating === 'demo_advanced'} disabled={!!creating} onClick={() => create('demo_advanced')}
              title="Vented enclosure with a fan curve, CPU and wall heat sinks, and a fan-failure transient">Cooling demo</Button>
            <Button variant="primary" icon={<Icon.Plus size={13} />} loading={creating === 'blank'} onClick={() => create('blank')}>New project</Button>
          </div>
          {error && <p role="alert" className="mb-4 flex items-center gap-2 rounded-xs border border-[#4a2326] bg-[#24171a] px-3 py-2 text-sm text-danger"><Icon.Error size={14} />{error}</p>}
          {list === null && !error && <div className="flex items-center gap-2 py-16 text-sm text-fg-muted"><Spinner />Loading projects…</div>}
          {list && list.length === 0 && (
            <div className="rounded-sm border border-dashed border-line-strong">
              <Empty title={q ? `No projects match “${q}”` : 'No projects yet'}>
                {!q && <>
                  <p className="mb-3">Start from a demonstration enclosure (an aluminium box with a CPU, regulator, power transistor and fan; or the cooling demo with vents, a fan curve and heat sinks) or from an empty enclosure. Demo inputs are illustrative.</p>
                  <div className="flex flex-wrap justify-center gap-2">
                    <Button variant="primary" loading={creating === 'demo'} disabled={!!creating} onClick={() => create('demo')}>Open basic demo</Button>
                    <Button loading={creating === 'demo_advanced'} disabled={!!creating} onClick={() => create('demo_advanced')}>Open cooling demo</Button>
                    <Button variant="ghost" loading={creating === 'blank'} disabled={!!creating} onClick={() => create('blank')}>Empty enclosure</Button>
                  </div>
                </>}
              </Empty>
            </div>
          )}
          {list && list.length > 0 && (
            <ul className="grid grid-cols-[repeat(auto-fill,minmax(260px,1fr))] gap-3">
              {list.map((p) => <Card key={p.id} p={p} onChanged={load} />)}
            </ul>
          )}
        </div>
      </div>
    </div>
  )
}
