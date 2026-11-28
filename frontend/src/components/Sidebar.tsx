import { useMemo, useState } from 'react'
import { useMaterials, useStale, useWS, newId } from '../store/workspace'
import type { Component, ComponentKind, Project } from '../types/project'
import { C0, CFM_M3S, fmt, fmtSig } from '../lib/units'
import { Button, Icon, KIND_ICON, Segmented, StatusChip } from './ui'
import { addConnection } from './Inspector'
import { addHeatSink, addVent } from './CoolingInspectors'
import { ventEffectiveArea } from '../lib/cooling'

type Tab = 'explorer' | 'library' | 'materials'

export function Sidebar() {
  const [tab, setTab] = useState<Tab>('explorer')
  return (
    <aside aria-label="Project explorer and libraries" className="flex h-full flex-col bg-panel">
      <div className="flex h-8 shrink-0 items-center border-b border-line px-2">
        <Segmented ariaLabel="Sidebar section" size="sm" value={tab} onChange={setTab}
          options={[{ value: 'explorer', label: 'Explorer' }, { value: 'library', label: 'Components' }, { value: 'materials', label: 'Materials' }]} />
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {tab === 'explorer' && <Explorer />}
        {tab === 'library' && <Library onAdded={() => setTab('explorer')} />}
        {tab === 'materials' && <Materials />}
      </div>
    </aside>
  )
}

function Row({ active, onClick, icon, label, meta, indent = 0, status }: {
  active: boolean; onClick: () => void; icon: React.ReactNode; label: string; meta?: string; indent?: number; status?: React.ReactNode
}) {
  return (
    <button onClick={onClick} aria-current={active || undefined}
      className={`group flex h-7 w-full items-center gap-2 pr-2 text-left text-sm transition-colors
        ${active ? 'bg-[#1e2a3f] text-fg shadow-[inset_2px_0_0_#5b9bff]' : 'text-fg hover:bg-panel-2'}`}
      style={{ paddingLeft: 10 + indent * 14 }}>
      <span className={active ? 'text-accent' : 'text-fg-muted'}>{icon}</span>
      <span className="min-w-0 flex-1 truncate">{label}</span>
      {status}
      {meta && <span className="shrink-0 text-xs tabular-nums text-fg-subtle">{meta}</span>}
    </button>
  )
}

function Group({ title, action, children }: { title: string; action?: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="py-1.5">
      <div className="flex h-7 items-center justify-between px-3"><span className="micro">{title}</span>{action}</div>
      {children}
    </div>
  )
}

function Explorer() {
  const p = useWS((s) => s.project)!
  const sel = useWS((s) => s.selection)
  const select = useWS((s) => s.select)
  const steady = useWS((s) => s.steady)
  const stale = useStale()
  const res = steady?.result.status === 'converged' ? steady.result : null
  const is = (t: string, id?: string) => sel.type === t && (id === undefined || ('id' in sel && sel.id === id))
  const ext = p.enclosure.size_m

  return (
    <div>
      <Group title="Model">
        <Row active={is('enclosure')} onClick={() => select({ type: 'enclosure' })} icon={<Icon.Box size={14} />}
          label="Enclosure" meta={`${fmt(ext.x * 1e3, 0)}×${fmt(ext.y * 1e3, 0)}×${fmt(ext.z * 1e3, 0)}`} />
        <Row active={is('environment')} onClick={() => select({ type: 'environment' })} icon={<Icon.Thermo size={14} />}
          label="Environment" meta={`${fmt(p.environment.ambient_temperature_k - C0, 1)} °C`} />
      </Group>
      <Group title={`Components · ${p.components.length}`}>
        {p.components.length === 0 && <p className="px-3 pb-2 text-xs text-fg-subtle">No components. Add from the Components tab.</p>}
        {p.components.map((c) => {
          const r = res?.components.find((x) => x.id === c.id)
          const Ico = KIND_ICON[c.kind] ?? Icon.Box
          return (
            <Row key={c.id} active={is('component', c.id)} onClick={() => select({ type: 'component', id: c.id })}
              icon={<Ico size={14} />} label={c.name}
              status={r && !stale ? <StatusChip status={r.status} compact /> : undefined}
              meta={r && !stale ? `${fmt(r.case_temperature_k - C0, 1)} °C` : `${fmt(c.power_w, c.power_w < 10 ? 1 : 0)} W`} />
          )
        })}
      </Group>
      <Group title={`Thermal connections · ${p.connections.length}`}
        action={<Button size="sm" variant="ghost" aria-label="Add thermal connection" icon={<Icon.Plus size={12} />} onClick={() => addConnection()} />}>
        {p.connections.map((cn) => {
          const e = res?.edges.find((x) => x.id === `conn:${cn.id}`)
          return (
            <Row key={cn.id} active={is('connection', cn.id)} onClick={() => select({ type: 'connection', id: cn.id })}
              icon={<Icon.Link size={14} />} label={cn.name}
              meta={e && !stale ? `${fmt(e.heat_flow_w, 2)} W` : cn.model.type === 'resistance' ? `${fmtSig(cn.model.resistance_k_w)} K/W` : 'layers'} />
          )
        })}
      </Group>
      <Group title={`Heat sinks · ${p.heat_sinks.length}`}
        action={<Button size="sm" variant="ghost" aria-label="Add heat sink" icon={<Icon.Plus size={12} />} onClick={() => addHeatSink()} />}>
        {p.heat_sinks.length === 0 && <p className="px-3 pb-2 text-xs text-fg-subtle">No heat sinks. Add one to a component or an outer wall.</p>}
        {p.heat_sinks.map((h) => {
          const r = res?.heat_sinks?.find((x) => x.id === h.id)
          return (
            <Row key={h.id} active={is('heatsink', h.id)} onClick={() => select({ type: 'heatsink', id: h.id })} icon={<Icon.Sink size={14} />}
              label={h.name} meta={r && !stale ? `${fmt(r.base_temperature_k - C0, 1)} °C` : h.mount.startsWith('wall:') ? `${h.mount.slice(5)} wall` : `${h.fin_count} fins`} />
          )
        })}
      </Group>
      <Group title={`Airflow · ${p.fans.length + p.vents.length}`}
        action={<div className="flex">
          <Button size="sm" variant="ghost" aria-label="Add vent opening" title="Add vent opening" icon={<Icon.Vent size={12} />} onClick={() => addVent(p.vents.length ? 'right' : 'left')} />
          <Button size="sm" variant="ghost" aria-label="Add fan" title="Add fan" icon={<Icon.Plus size={12} />} onClick={() => addFan()} />
        </div>}>
        {p.fans.length === 0 && p.vents.length === 0 && <p className="px-3 pb-2 text-xs text-fg-subtle">Sealed enclosure: natural convection and radiation only.</p>}
        {p.fans.map((f) => {
          const op = res?.airflow && 'fans' in res.airflow ? res.airflow.fans.find((x) => x.id === f.id) : undefined
          const flow = f.airflow_mode === 'curve' ? (op && !stale ? op.flow_m3_s : null) : f.operating_airflow_m3_s
          return (
            <Row key={f.id} active={is('fan', f.id)} onClick={() => select({ type: 'fan', id: f.id })} icon={<Icon.Fan size={14} />}
              label={f.name + (f.enabled ? '' : ' (off)')} meta={flow === null ? 'fan curve' : `${fmt(flow / CFM_M3S, 2)} CFM`} />
          )
        })}
        {p.vents.map((v) => (
          <Row key={v.id} active={is('vent', v.id)} onClick={() => select({ type: 'vent', id: v.id })} icon={<Icon.Vent size={14} />}
            label={v.name} meta={`${v.face} · ${fmt(ventEffectiveArea(v) * 1e6, 0)} mm²`} />
        ))}
      </Group>
    </div>
  )
}

export function addFan() {
  const { update, select } = useWS.getState()
  const id = newId('fan')
  update((d) => {
    const t = d.enclosure.wall_thickness_m
    d.fans.push({ id, name: `Fan ${d.fans.length + 1}`, enabled: true, face: 'left', airflow_mode: 'manual', operating_airflow_m3_s: 2 * CFM_M3S,
      curve: [], curve_density_kg_m3: 1.2, rated_free_air_flow_m3_s: null, heat_to_air_w: 0, diameter_m: 0.04,
      position_m: { x: 0, y: (d.enclosure.size_m.y - 2 * t) / 2, z: (d.enclosure.size_m.z - 2 * t) / 2 } })
  })
  select({ type: 'fan', id })
}

// ---------------------------------------------------------------------------------------
interface Template { kind: ComponentKind; name: string; size_mm: [number, number, number]; power: number; material: string; rjc: number | null; limit_c: number | null; basis: 'case' | 'junction'; onBoard: boolean; note: string }
const TEMPLATES: Template[] = [
  { kind: 'cpu', name: 'CPU (BGA)', size_mm: [35, 35, 2.5], power: 10, material: 'mold-compound', rjc: 0.5, limit_c: 100, basis: 'junction', onBoard: true, note: '35×35 mm BGA' },
  { kind: 'gpu', name: 'GPU', size_mm: [40, 40, 2.5], power: 20, material: 'mold-compound', rjc: 0.3, limit_c: 95, basis: 'junction', onBoard: true, note: '40×40 mm package' },
  { kind: 'vrm', name: 'Voltage regulator', size_mm: [12, 12, 1.5], power: 2, material: 'mold-compound', rjc: 2, limit_c: 125, basis: 'junction', onBoard: true, note: 'QFN-type module' },
  { kind: 'transistor', name: 'Power transistor', size_mm: [10, 4.5, 15], power: 5, material: 'mold-compound', rjc: 1.5, limit_c: 150, basis: 'junction', onBoard: false, note: 'TO-220-like body' },
  { kind: 'battery', name: 'Battery cell', size_mm: [60, 20, 40], power: 1.5, material: 'li-ion-effective', rjc: null, limit_c: 60, basis: 'case', onBoard: false, note: 'Prismatic, lumped' },
  { kind: 'pcb', name: 'Circuit board', size_mm: [150, 100, 1.6], power: 0, material: 'pcb-effective', rjc: null, limit_c: 105, basis: 'case', onBoard: false, note: 'Effective k, copper planes' },
  { kind: 'heatsink', name: 'Solid block (lumped)', size_mm: [40, 40, 15], power: 0, material: 'al-6061-t6', rjc: null, limit_c: null, basis: 'case', onBoard: false, note: 'No fins; for fins use Cooling below' },
  { kind: 'generic', name: 'Generic block', size_mm: [20, 20, 10], power: 1, material: 'al-6061-t6', rjc: null, limit_c: null, basis: 'case', onBoard: false, note: 'Any heat source' },
]

function overlaps(a: { p: number[]; s: number[] }, cs: Component[]) {
  return cs.some((c) => {
    const bp = [c.position_m.x, c.position_m.y, c.position_m.z], bs = [c.size_m.x, c.size_m.y, c.size_m.z]
    return [0, 1, 2].every((k) => Math.min(a.p[k] + a.s[k], bp[k] + bs[k]) - Math.max(a.p[k], bp[k]) > 1e-7)
  })
}

export function placeComponent(p: Project, s: [number, number, number], onBoard: boolean): [number, number, number] {
  const t = p.enclosure.wall_thickness_m
  const cav = [p.enclosure.size_m.x - 2 * t, p.enclosure.size_m.y - 2 * t, p.enclosure.size_m.z - 2 * t]
  const pcb = onBoard ? p.components.find((c) => c.kind === 'pcb') : undefined
  const region = pcb
    ? { x0: pcb.position_m.x, y0: pcb.position_m.y, x1: pcb.position_m.x + pcb.size_m.x, y1: pcb.position_m.y + pcb.size_m.y, z: pcb.position_m.z + pcb.size_m.z }
    : { x0: 0, y0: 0, x1: cav[0], y1: cav[1], z: 0 }
  const step = 0.005
  const cx = (region.x0 + region.x1) / 2, cy = (region.y0 + region.y1) / 2
  const cands: [number, number][] = []
  for (let x = region.x0 + 0.005; x + s[0] <= region.x1 - 0.002 + 1e-9; x += step)
    for (let y = region.y0 + 0.005; y + s[1] <= region.y1 - 0.002 + 1e-9; y += step) cands.push([x, y])
  cands.sort((a, b) => Math.hypot(a[0] + s[0] / 2 - cx, a[1] + s[1] / 2 - cy) - Math.hypot(b[0] + s[0] / 2 - cx, b[1] + s[1] / 2 - cy))
  for (const [x, y] of cands) {
    const box = { p: [x, y, region.z], s }
    if (region.z + s[2] <= cav[2] && !overlaps(box, p.components)) return [+x.toFixed(4), +y.toFixed(4), +region.z.toFixed(6)]
  }
  return [0, 0, 0]
}

function Library({ onAdded }: { onAdded: () => void }) {
  const update = useWS((s) => s.update)
  const select = useWS((s) => s.select)
  const add = (tp: Template) => {
    const p = useWS.getState().project!
    const s = tp.size_mm.map((v) => v / 1000) as [number, number, number]
    const pos = placeComponent(p, s, tp.onBoard)
    const id = newId('cmp')
    const count = p.components.filter((c) => c.kind === tp.kind).length
    update((d) => {
      d.components.push({
        id, name: count ? `${tp.name} ${count + 1}` : tp.name, kind: tp.kind, material_id: tp.material,
        position_m: { x: pos[0], y: pos[1], z: pos[2] }, size_m: { x: s[0], y: s[1], z: s[2] },
        power_w: tp.power, junction_to_case_k_w: tp.rjc, temperature_limit_k: tp.limit_c === null ? null : tp.limit_c + C0, limit_basis: tp.basis,
      })
    })
    select({ type: 'component', id })
    onAdded()
  }
  return (
    <div className="p-2">
      <p className="px-1 pb-2 text-xs text-fg-subtle">Templates use illustrative values. Replace power, R_jc and limits with datasheet data.</p>
      <ul className="space-y-px">
        {TEMPLATES.map((tp) => {
          const Ico = KIND_ICON[tp.kind] ?? Icon.Box
          return (
            <li key={tp.name}>
              <button onClick={() => add(tp)} className="group flex w-full items-center gap-2.5 rounded-xs px-2 py-1.5 text-left hover:bg-panel-2 active:bg-raised">
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xs border border-line bg-panel-2 text-fg-muted group-hover:text-fg"><Ico size={16} /></span>
                <span className="min-w-0 flex-1">
                  <span className="block text-sm text-fg">{tp.name}</span>
                  <span className="block truncate text-xs text-fg-subtle">{tp.size_mm.join('×')} mm · {tp.power} W · {tp.note}</span>
                </span>
                <Icon.Plus size={14} />
              </button>
            </li>
          )
        })}
      </ul>
      <div className="micro px-1 pb-1 pt-4">Cooling</div>
      <ul className="space-y-px">
        {([
          [Icon.Sink, 'Plate-fin heat sink', 'On the selected or hottest component', () => addHeatSink()],
          [Icon.Fan, 'Fan', 'Fixed flow or datasheet fan curve', () => addFan()],
          [Icon.Vent, 'Vent opening', 'Grille in a wall; sets the flow path', () => addVent(useWS.getState().project!.vents.length ? 'right' : 'left')],
        ] as const).map(([Ico, name, note, run]) => (
          <li key={name}>
            <button onClick={() => { run(); onAdded() }} className="group flex w-full items-center gap-2.5 rounded-xs px-2 py-1.5 text-left hover:bg-panel-2 active:bg-raised">
              <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xs border border-line bg-panel-2 text-fg-muted group-hover:text-fg"><Ico size={16} /></span>
              <span className="min-w-0 flex-1">
                <span className="block text-sm text-fg">{name}</span>
                <span className="block truncate text-xs text-fg-subtle">{note}</span>
              </span>
              <Icon.Plus size={14} />
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}

function Materials() {
  const mats = useMaterials()
  const sel = useWS((s) => s.selection)
  const select = useWS((s) => s.select)
  const update = useWS((s) => s.update)
  const [q, setQ] = useState('')
  const list = useMemo(() => mats.filter((m) => (m.name + m.category).toLowerCase().includes(q.toLowerCase())), [mats, q])
  const cats = [...new Set(list.map((m) => m.category))]
  return (
    <div>
      <div className="sticky top-0 z-10 space-y-2 border-b border-line bg-panel p-2">
        <label className="flex h-7 items-center gap-1.5 rounded-xs border border-line-strong bg-panel-2 px-2 focus-within:border-accent">
          <Icon.Search size={13} />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search materials" aria-label="Search materials"
            className="min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-fg-subtle" style={{ outline: 'none' }} />
        </label>
        <Button size="sm" className="w-full" icon={<Icon.Plus size={12} />} onClick={() => {
          const id = newId('mat')
          update((d) => { d.custom_materials.push({ id, name: 'Custom material', category: 'custom', conductivity_w_mk: 1, density_kg_m3: 1000, specific_heat_j_kgk: 1000, emissivity: null, conductivity_table: null, basis: 'user', source: 'User-defined' }) })
          select({ type: 'material', id })
        }}>New custom material</Button>
      </div>
      {list.length === 0 && <p className="p-3 text-xs text-fg-subtle">No materials match “{q}”.</p>}
      {cats.map((cat) => (
        <div key={cat} className="py-1">
          <div className="micro px-3 py-1">{cat}</div>
          {list.filter((m) => m.category === cat).map((m) => (
            <button key={m.id} onClick={() => select({ type: 'material', id: m.id })}
              className={`flex w-full items-center gap-2 px-3 py-1 text-left text-sm hover:bg-panel-2 ${sel.type === 'material' && sel.id === m.id ? 'bg-[#1e2a3f] shadow-[inset_2px_0_0_#5b9bff]' : ''}`}>
              <span className="min-w-0 flex-1 truncate">{m.name}</span>
              <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${m.basis === 'reference' ? 'bg-ok' : m.basis === 'typical' ? 'bg-warn' : 'bg-info'}`}
                title={m.basis === 'reference' ? 'Handbook reference' : m.basis === 'typical' ? 'Typical illustrative' : 'User-defined'} aria-hidden />
              <span className="shrink-0 text-xs tabular-nums text-fg-subtle">{fmtSig(m.conductivity_w_mk)} W/m·K</span>
            </button>
          ))}
        </div>
      ))}
      <div className="flex flex-wrap gap-x-3 gap-y-1 border-t border-line p-3 text-xs text-fg-subtle">
        <span className="flex items-center gap-1"><span className="h-1.5 w-1.5 rounded-full bg-ok" />reference</span>
        <span className="flex items-center gap-1"><span className="h-1.5 w-1.5 rounded-full bg-warn" />typical / illustrative</span>
        <span className="flex items-center gap-1"><span className="h-1.5 w-1.5 rounded-full bg-info" />custom</span>
      </div>
    </div>
  )
}
