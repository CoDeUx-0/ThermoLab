import { useMemo } from 'react'
import { useMaterials, useStale, useWS, newId } from '../store/workspace'
import { FACES, type Component, type ComponentKind, type Connection, type Cutout, type FaceName, type Material, type Project } from '../types/project'
import { cutoutIssue, solidArea } from '../lib/outline'
import { C0, U, degC, fmt, fmtSig } from '../lib/units'
import { Button, Empty, Grid, Icon, IconButton, Kbd, NumberField, PanelHeader, ReadOnly, Section, Segmented, Select, StatusChip, TextField, Toggle } from './ui'
import { AirflowPathSection, FanInspector, HeatSinkInspector, VentInspector, addHeatSink } from './CoolingInspectors'

const KINDS: { value: ComponentKind; label: string }[] = [
  { value: 'cpu', label: 'CPU' }, { value: 'gpu', label: 'GPU' }, { value: 'vrm', label: 'Voltage regulator' },
  { value: 'transistor', label: 'Power transistor' }, { value: 'battery', label: 'Battery cell' }, { value: 'pcb', label: 'Circuit board' },
  { value: 'heatsink', label: 'Heat sink (lumped block)' }, { value: 'generic', label: 'Generic block' },
]

export function materialOptions(mats: Material[]) {
  return mats.map((m) => ({ value: m.id, label: m.name + (m.basis === 'typical' ? ' · typical' : m.basis === 'user' ? ' · custom' : ''), group: cap(m.category) }))
}
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)

export function nodeRefOptions(p: Project) {
  return [
    ...p.components.map((c) => ({ value: `component:${c.id}`, label: c.name, group: 'Components' })),
    ...p.heat_sinks.map((h) => ({ value: `heatsink:${h.id}`, label: `${h.name} (base)`, group: 'Heat sinks' })),
    { value: 'air', label: 'Internal air', group: 'Enclosure' },
    ...FACES.map((f) => ({ value: `wall:${f}`, label: `Wall · ${f} (inner surface)`, group: 'Enclosure' })),
  ]
}

export function refLabel(p: Project, ref: string): string {
  if (ref === 'air') return 'Internal air'
  if (ref.startsWith('wall:')) return `Wall ${ref.slice(5)}`
  if (ref.startsWith('heatsink:')) return p.heat_sinks.find((h) => `heatsink:${h.id}` === ref)?.name ?? ref
  return p.components.find((c) => `component:${c.id}` === ref)?.name ?? ref
}

export function Inspector() {
  const sel = useWS((s) => s.selection)
  const project = useWS((s) => s.project)!
  let body: React.ReactNode
  let title = 'Inspector'
  if (sel.type === 'enclosure') { title = 'Enclosure'; body = <EnclosureInspector /> }
  else if (sel.type === 'environment') { title = 'Environment'; body = <EnvironmentInspector /> }
  else if (sel.type === 'component') {
    const c = project.components.find((x) => x.id === sel.id)
    title = 'Component'; body = c ? <ComponentInspector c={c} /> : <Empty title="Component no longer exists" />
  } else if (sel.type === 'connection') {
    const c = project.connections.find((x) => x.id === sel.id)
    title = 'Thermal connection'; body = c ? <ConnectionInspector cn={c} /> : <Empty title="Connection no longer exists" />
  } else if (sel.type === 'fan') {
    const f = project.fans.find((x) => x.id === sel.id)
    title = 'Fan'; body = f ? <FanInspector fan={f} /> : <Empty title="Fan no longer exists" />
  } else if (sel.type === 'vent') {
    const v = project.vents.find((x) => x.id === sel.id)
    title = 'Vent opening'; body = v ? <VentInspector vent={v} /> : <Empty title="Vent no longer exists" />
  } else if (sel.type === 'heatsink') {
    const h = project.heat_sinks.find((x) => x.id === sel.id)
    title = 'Heat sink'; body = h ? <HeatSinkInspector hs={h} /> : <Empty title="Heat sink no longer exists" />
  } else if (sel.type === 'material') { title = 'Material'; body = <MaterialInspector id={sel.id} /> }
  else body = <NothingSelected />
  return (
    <aside aria-labelledby="inspector-title" className="flex h-full flex-col bg-panel">
      <PanelHeader title={title} id="inspector-title" />
      <div className="min-h-0 flex-1 overflow-y-auto">{body}</div>
    </aside>
  )
}

function NothingSelected() {
  const p = useWS((s) => s.project)!
  const total = p.components.reduce((a, c) => a + c.power_w, 0) + p.fans.filter((f) => f.enabled).reduce((a, f) => a + f.heat_to_air_w, 0)
  return (
    <div>
      <Section title="Project">
        <ReadOnly label="Components" value={String(p.components.length)} />
        <ReadOnly label="Thermal connections" value={String(p.connections.length)} />
        <ReadOnly label="Heat sinks · vents · fans" value={`${p.heat_sinks.length} · ${p.vents.length} · ${p.fans.length}`} />
        <ReadOnly label="Total heat input" value={fmt(total, 2)} unit="W" />
        <ReadOnly label="Ambient" value={degC(p.environment.ambient_temperature_k)} unit="°C" />
      </Section>
      <Section title="Shortcuts">
        <ul className="space-y-1.5 text-xs text-fg-muted">
          {[['Undo / redo', 'Ctrl Z / Ctrl Shift Z'], ['Run steady state', 'Ctrl Enter'], ['Save now', 'Ctrl S'],
            ['Nudge selection 1 / 10 mm', '← → ↑ ↓ / Shift'], ['Duplicate / delete', 'Ctrl D / Del'], ['Top / front / side / 3D view', '1 / 2 / 3 / 4'], ['Move in Z (3D view)', 'PgUp / PgDn'],
            ['Fit view · grid', 'F · G'], ['Pan', 'Drag empty space · Alt-drag'], ['Disable alignment snap', 'hold Shift']].map(([a, b]) => (
            <li key={a} className="flex justify-between gap-3"><span>{a}</span><Kbd>{b}</Kbd></li>
          ))}
        </ul>
      </Section>
    </div>
  )
}

// ---------------------------------------------------------------------------------------
function EnclosureInspector() {
  const p = useWS((s) => s.project)!
  const update = useWS((s) => s.update)
  const mats = useMaterials()
  const e = p.enclosure
  const t = e.wall_thickness_m
  const cav = { x: e.size_m.x - 2 * t, y: e.size_m.y - 2 * t, z: e.size_m.z - 2 * t }
  const mat = mats.find((m) => m.id === e.material_id)
  const shell = e.size_m.x * e.size_m.y * e.size_m.z - cav.x * cav.y * cav.z
  const minDim = Math.min(e.size_m.x, e.size_m.y, e.size_m.z)
  const compVol = p.components.reduce((a, c) => a + c.size_m.x * c.size_m.y * c.size_m.z, 0)
  const fits = (ax: 'x' | 'y' | 'z', ext: number) => p.components.every((c) => c.position_m[ax] + c.size_m[ax] <= ext - 2 * t + 1e-9)

  return (
    <div>
      <Section title="External dimensions">
        <Grid cols={3}>
          {(['x', 'y', 'z'] as const).map((ax) => (
            <NumberField key={ax} label={{ x: 'Length X', y: 'Width Y', z: 'Height Z' }[ax]} unit={U.mm} value={e.size_m[ax]} min={0} minExclusive digits={2}
              validate={(v) => (v / 1000 <= 2 * t ? 'Smaller than 2 × wall' : !fits(ax, v / 1000) ? 'Components would fall outside' : null)}
              onCommit={(v) => update((d) => { d.enclosure.size_m[ax] = v! })} />
          ))}
        </Grid>
        <NumberField label="Wall thickness" unit={U.mm} value={t} min={0} minExclusive digits={2} step={0.5}
          validate={(v) => (2 * v / 1000 >= minDim ? 'Leaves no internal cavity' : null)}
          onCommit={(v) => update((d) => { d.enclosure.wall_thickness_m = v! })} />
      </Section>
      <Section title="Wall material">
        <Select ariaLabel="Wall material" value={e.material_id} options={materialOptions(mats)} onChange={(v) => update((d) => { d.enclosure.material_id = v })} />
        {mat && <p className="text-xs text-fg-subtle">k = {fmtSig(mat.conductivity_w_mk)} W/m·K · ε = {mat.emissivity ?? '—'} · {mat.basis === 'typical' ? 'typical illustrative values' : mat.basis === 'reference' ? 'handbook reference' : 'user-defined'}</p>}
        <Toggle label="Override outer emissivity" checked={e.outer_emissivity !== null}
          hint="Emissivity depends on surface finish (paint, anodising, oxidation)."
          onChange={(on) => update((d) => { d.enclosure.outer_emissivity = on ? (mat?.emissivity ?? 0.9) : null })} />
        {e.outer_emissivity !== null && (
          <NumberField label="Outer emissivity ε" unit={U.none} value={e.outer_emissivity} min={0} max={1} digits={3} step={0.05}
            onCommit={(v) => update((d) => { d.enclosure.outer_emissivity = v })} />
        )}
      </Section>
      <Section title="Face boundary conditions">
        {FACES.map((f) => <FaceRow key={f} face={f} />)}
      </Section>
      <Section title="Derived · calculated">
        <ReadOnly label="Cavity" value={`${fmt(cav.x * 1e3)} × ${fmt(cav.y * 1e3)} × ${fmt(cav.z * 1e3)}`} unit="mm" />
        <ReadOnly label="Internal air volume" value={fmt((cav.x * cav.y * cav.z - compVol) * 1e6, 1)} unit="cm³" />
        <ReadOnly label="Outer surface area" value={fmt(2 * (e.size_m.x * e.size_m.y + e.size_m.x * e.size_m.z + e.size_m.y * e.size_m.z) * 1e4, 1)} unit="cm²" />
        {mat && <ReadOnly label="Wall mass" value={fmt(shell * mat.density_kg_m3 * 1e3, 0)} unit="g" />}
      </Section>
    </div>
  )
}

function FaceRow({ face }: { face: FaceName }) {
  const fb = useWS((s) => s.project!.enclosure.faces[face])
  const update = useWS((s) => s.update)
  return (
    <div className="grid grid-cols-[56px_1fr] items-start gap-2">
      <span className="pt-1.5 text-xs capitalize text-fg-muted">{face}</span>
      <div className="space-y-1.5">
        <Select ariaLabel={`${face} face boundary`} value={fb.type}
          options={[{ value: 'ambient', label: 'Convection + radiation to ambient' }, { value: 'adiabatic', label: 'Adiabatic (insulated)' }, { value: 'fixed_temperature', label: 'Fixed temperature' }]}
          onChange={(v) => update((d) => { d.enclosure.faces[face] = { type: v, temperature_k: v === 'fixed_temperature' ? (fb.temperature_k ?? d.environment.ambient_temperature_k) : null } })} />
        {fb.type === 'fixed_temperature' && (
          <NumberField ariaLabel={`${face} face temperature`} unit={U.degC} value={fb.temperature_k} min={-273.15} minExclusive digits={2} inline
            onCommit={(v) => update((d) => { d.enclosure.faces[face].temperature_k = v })} />
        )}
      </div>
    </div>
  )
}

// ---------------------------------------------------------------------------------------
export function EnvironmentInspector() {
  const env = useWS((s) => s.project!.environment)
  const update = useWS((s) => s.update)
  return (
    <div>
      <Section title="Ambient">
        <NumberField label="Ambient air temperature" unit={U.degC} value={env.ambient_temperature_k} min={-273.15} minExclusive digits={2}
          onCommit={(v) => update((d) => { d.environment.ambient_temperature_k = v! })} />
        <Toggle label="Radiation surroundings = ambient" checked={env.surroundings_temperature_k === null}
          onChange={(on) => update((d) => { d.environment.surroundings_temperature_k = on ? null : d.environment.ambient_temperature_k })} />
        {env.surroundings_temperature_k !== null && (
          <NumberField label="Surroundings temperature" unit={U.degC} value={env.surroundings_temperature_k} min={-273.15} minExclusive digits={2}
            onCommit={(v) => update((d) => { d.environment.surroundings_temperature_k = v })} />
        )}
        <NumberField label="Air pressure" unit={U.kPa} value={env.pressure_pa} min={0} minExclusive digits={3}
          hint="Affects air density and natural convection (altitude)."
          onCommit={(v) => update((d) => { d.environment.pressure_pa = v! })} />
      </Section>
      <Section title="External convection">
        <NumberField label="External air velocity" unit={U.ms} value={env.external_air_velocity_m_s} min={0} digits={2} step={0.1}
          hint="0 = still air (natural convection only). Flow assumed along X."
          onCommit={(v) => update((d) => { d.environment.external_air_velocity_m_s = v! })} />
        <ConvectionMode which="external_convection" />
        <Toggle label="External radiation" checked={env.radiation_enabled}
          hint="Grey surfaces to large isothermal surroundings."
          onChange={(v) => update((d) => { d.environment.radiation_enabled = v })} />
      </Section>
      <Section title="Internal convection">
        <ConvectionMode which="internal_convection" />
        <p className="text-xs text-fg-subtle">With active fans, internal velocity is estimated as airflow ÷ free cavity cross-section and combined with natural convection.</p>
      </Section>
      <AirflowPathSection />
    </div>
  )
}

function ConvectionMode({ which }: { which: 'external_convection' | 'internal_convection' }) {
  const cs = useWS((s) => s.project!.environment[which])
  const update = useWS((s) => s.update)
  return (
    <>
      <Select ariaLabel={`${which.replace('_', ' ')} coefficient`} value={cs.mode}
        options={[{ value: 'correlation', label: 'Correlation (Incropera, flat plates)' }, { value: 'manual', label: 'Manual h (measured / independent)' }]}
        onChange={(v) => update((d) => { d.environment[which] = { mode: v, h_manual_w_m2k: v === 'manual' ? (cs.h_manual_w_m2k ?? 5) : null } })} />
      {cs.mode === 'manual' && (
        <NumberField label="Heat transfer coefficient h" unit={U.hcoef} value={cs.h_manual_w_m2k} min={0} minExclusive digits={2}
          onCommit={(v) => update((d) => { d.environment[which].h_manual_w_m2k = v })} />
      )}
    </>
  )
}

// ---------------------------------------------------------------------------------------
function ComponentInspector({ c }: { c: Component }) {
  const p = useWS((s) => s.project)!
  const update = useWS((s) => s.update)
  const select = useWS((s) => s.select)
  const steady = useWS((s) => s.steady)
  const stale = useStale()
  const mats = useMaterials()
  const t = p.enclosure.wall_thickness_m
  const cav = { x: p.enclosure.size_m.x - 2 * t, y: p.enclosure.size_m.y - 2 * t, z: p.enclosure.size_m.z - 2 * t }
  const set = (fn: (x: Component) => void) => update((d) => { const x = d.components.find((k) => k.id === c.id); if (x) fn(x) })
  const res = steady?.result.status === 'converged' ? steady.result.components.find((r) => r.id === c.id) : undefined
  const m = mats.find((x) => x.id === c.material_id)
  const vol = useMemo(() => solidArea(c) * c.size_m.z, [c])

  return (
    <div>
      <Section title="Identity" actions={
        <div className="flex gap-1">
          <Button size="sm" variant="ghost" icon={<Icon.Copy size={12} />} onClick={() => duplicateComponent(c.id)} title="Duplicate (Ctrl D)">Duplicate</Button>
          <Button size="sm" variant="danger" icon={<Icon.Trash size={12} />} onClick={() => { deleteComponent(c.id); select({ type: 'none' }) }} title="Delete (Del)">Delete</Button>
        </div>}>
        <TextField label="Name" value={c.name} onCommit={(v) => set((x) => { x.name = v })} />
        <Select label="Type" value={c.kind} options={KINDS} onChange={(v) => set((x) => { x.kind = v })} />
        <Select label="Material" value={c.material_id} options={materialOptions(mats)} onChange={(v) => set((x) => { x.material_id = v })} />
      </Section>
      <Section title="Geometry">
        <div className="text-xs text-fg-muted">Position (min corner, from inner cavity origin)</div>
        <Grid cols={3}>
          {(['x', 'y', 'z'] as const).map((ax) => (
            <NumberField key={ax} label={ax.toUpperCase()} unit={U.mm} value={c.position_m[ax]} min={0} digits={2}
              max={+((cav[ax] - c.size_m[ax]) * 1000).toFixed(3)}
              onCommit={(v) => set((x) => { x.position_m[ax] = v! })} />
          ))}
        </Grid>
        <div className="text-xs text-fg-muted">Size</div>
        <Grid cols={3}>
          {(['x', 'y', 'z'] as const).map((ax) => (
            <NumberField key={ax} label={{ x: 'Length', y: 'Width', z: 'Height' }[ax]} unit={U.mm} value={c.size_m[ax]} min={0} minExclusive digits={2}
              max={+((cav[ax] - c.position_m[ax]) * 1000).toFixed(3)}
              onCommit={(v) => set((x) => { x.size_m[ax] = v! })} />
          ))}
        </Grid>
      </Section>
      <CutoutsSection c={c} set={set} />
      <Section title="Thermal">
        <NumberField label="Heat generation" unit={U.W} value={c.power_w} min={0} digits={3} step={0.5}
          onCommit={(v) => set((x) => { x.power_w = v! })} />
        <NumberField label="Junction-to-case resistance R_jc" unit={U.KperW} value={c.junction_to_case_k_w} min={0} minExclusive digits={3} allowEmpty
          placeholder="not modelled" hint="From the datasheet. Leave empty if unknown: no junction temperature is then reported."
          onCommit={(v) => set((x) => { x.junction_to_case_k_w = v })} />
        <Grid>
          <NumberField label="Temperature limit" unit={U.degC} value={c.temperature_limit_k} min={-273.15} minExclusive digits={1} allowEmpty placeholder="none"
            onCommit={(v) => set((x) => { x.temperature_limit_k = v })} />
          <Select label="Limit applies to" value={c.limit_basis} options={[{ value: 'case', label: 'Case / body' }, { value: 'junction', label: 'Junction' }]}
            onChange={(v) => set((x) => { x.limit_basis = v })} />
        </Grid>
        {c.limit_basis === 'junction' && c.junction_to_case_k_w === null && c.temperature_limit_k !== null && (
          <p className="flex gap-1.5 text-xs text-warn"><Icon.Warn size={12} />Junction limit cannot be evaluated without R_jc.</p>
        )}
        {m && <ReadOnly label="Thermal capacitance ρ·cp·V" value={fmtSig(m.density_kg_m3 * m.specific_heat_j_kgk * vol)} unit="J/K" />}
      </Section>
      {res && (
        <Section title={stale ? 'Results · out of date' : 'Results · calculated'}>
          <div className={stale ? 'opacity-60' : ''}>
            <div className="mb-2"><StatusChip status={res.status} /></div>
            <div className="space-y-1.5">
              <ReadOnly label="Case / body temperature" value={degC(res.case_temperature_k)} unit="°C" />
              <ReadOnly label="Junction temperature" value={res.junction_temperature_k ? degC(res.junction_temperature_k) : 'not modelled'} unit={res.junction_temperature_k ? '°C' : undefined} />
              <ReadOnly label="Rise over ambient" value={fmt(res.temperature_rise_k)} unit="K" />
              {res.margin_k !== null && <ReadOnly label={`Margin to ${res.limit_basis} limit`} value={fmt(res.margin_k)} unit="K"
                tone={res.status === 'exceeded' ? 'danger' : res.status === 'approaching' ? 'warn' : 'ok'} />}
              {res.biot !== null && <ReadOnly label="Biot number (lumped check)" value={fmtSig(res.biot, 2)} tone={res.biot > 0.1 ? 'warn' : undefined} />}
            </div>
            {res.heat_paths.length > 0 && (
              <div className="mt-3">
                <div className="mb-1 text-xs text-fg-muted">Heat leaving this node</div>
                <HeatPathBars paths={res.heat_paths} total={Math.max(res.power_w, res.heat_paths.reduce((a, x) => a + Math.max(0, x.heat_w), 0))} />
              </div>
            )}
          </div>
        </Section>
      )}
      <SinksOn c={c} />
      <ConnectionsOf ref_={`component:${c.id}`} />
    </div>
  )
}

function CutoutsSection({ c, set }: { c: Component; set: (fn: (x: Component) => void) => void }) {
  const cuts = c.cutouts ?? []
  const area = useMemo(() => solidArea(c), [c])
  const full = c.size_m.x * c.size_m.y
  const add = (shape: Cutout['shape']) => set((x) => {
    const r = 0.0016 + 0.0024 // default: 3.2 mm mounting hole 4 mm in from the front-left corner
    x.cutouts = [...(x.cutouts ?? []), shape === 'circle'
      ? { shape, center_x_m: Math.min(r, x.size_m.x / 2), center_y_m: Math.min(r, x.size_m.y / 2), width_m: Math.min(0.0032, 0.5 * Math.min(x.size_m.x, x.size_m.y)), height_m: 0 }
      : { shape, center_x_m: x.size_m.x / 2, center_y_m: x.size_m.y / 2, width_m: Math.min(0.01, x.size_m.x / 4), height_m: Math.min(0.01, x.size_m.y / 4) }]
  })
  const edit = (i: number, fn: (k: Cutout) => void) => set((x) => { const k = x.cutouts?.[i]; if (k) fn(k) })
  return (
    <Section title={cuts.length ? `Cut-outs · ${cuts.length}` : 'Cut-outs'} actions={
      <div className="flex gap-1">
        <Button size="sm" variant="ghost" icon={<Icon.Plus size={12} />} onClick={() => add('circle')} title="Add a round hole (default Ø 3.2 mm mounting hole)">Hole</Button>
        <Button size="sm" variant="ghost" icon={<Icon.Plus size={12} />} onClick={() => add('rect')} title="Add a rectangular cut-out, slot or notch">Rect</Button>
      </div>}>
      {!cuts.length && <p className="text-xs text-fg-subtle">None. Holes, slots, notches and cut corners through the part change its area, surface and the 2D field.</p>}
      {cuts.map((k, i) => {
        const issue = cutoutIssue(c, k)
        return (
          <div key={i} className={`space-y-2 rounded-xs border p-2 ${issue ? 'border-danger/50' : 'border-line'}`}>
            <div className="flex items-center gap-2">
              <span className="text-xs font-medium text-fg">Cut-out {i + 1}</span>
              <Segmented ariaLabel={`Cut-out ${i + 1} shape`} size="sm" value={k.shape}
                onChange={(v) => edit(i, (x) => { x.shape = v; if (v === 'rect' && !(x.height_m > 0)) x.height_m = x.width_m })}
                options={[{ value: 'circle', label: 'Circle' }, { value: 'rect', label: 'Rect' }]} />
              <IconButton className="ml-auto" label={`Remove cut-out ${i + 1}`} onClick={() => set((x) => { x.cutouts = (x.cutouts ?? []).filter((_, j) => j !== i) })}><Icon.Trash size={12} /></IconButton>
            </div>
            <Grid>
              <NumberField label="Centre from left" unit={U.mm} value={k.center_x_m} digits={2} onCommit={(v) => edit(i, (x) => { x.center_x_m = v! })} />
              <NumberField label="Centre from front" unit={U.mm} value={k.center_y_m} digits={2} onCommit={(v) => edit(i, (x) => { x.center_y_m = v! })} />
              <NumberField label={k.shape === 'circle' ? 'Diameter' : 'Width (x)'} unit={U.mm} value={k.width_m} min={0} minExclusive digits={2}
                onCommit={(v) => edit(i, (x) => { x.width_m = v! })} />
              {k.shape === 'rect' && <NumberField label="Height (y)" unit={U.mm} value={k.height_m} min={0} minExclusive digits={2}
                onCommit={(v) => edit(i, (x) => { x.height_m = v! })} />}
            </Grid>
            {issue && <p className="flex gap-1.5 text-xs text-danger" role="alert"><Icon.Warn size={12} />{issue}</p>}
          </div>
        )
      })}
      {cuts.length > 0 && (
        <p className={`text-xs tabular-nums ${area < 0.05 * full ? 'text-danger' : 'text-fg-muted'}`}>
          Solid area {fmt(area * 1e6, 0)} of {fmt(full * 1e6, 0)} mm² ({fmt((100 * area) / full, 1)} %). May extend past the edge for notches and cut corners. Cut-outs go through the full thickness, in the 2D plate and the 3D block field alike.
        </p>
      )}
    </Section>
  )
}

function SinksOn({ c }: { c: Component }) {
  const all = useWS((s) => s.project!.heat_sinks)
  const sinks = useMemo(() => all.filter((h) => h.mount === `component:${c.id}`), [all, c.id])
  const select = useWS((s) => s.select)
  if (c.kind === 'pcb') return null
  return (
    <Section title="Heat sink" actions={sinks.length === 0 ? <Button size="sm" variant="ghost" icon={<Icon.Plus size={12} />} onClick={() => addHeatSink()}>Add</Button> : undefined}>
      {sinks.length === 0 ? <p className="text-xs text-fg-subtle">None. A plate-fin sink on the top face adds a fin-array convection path.</p> : (
        <ul className="space-y-1">
          {sinks.map((h) => (
            <li key={h.id}>
              <button onClick={() => select({ type: 'heatsink', id: h.id })} className="flex w-full items-center gap-2 rounded-xs px-1.5 py-1 text-left text-xs hover:bg-panel-2">
                <Icon.Sink size={12} /><span className="truncate">{h.name}</span>
                <span className="ml-auto text-fg-subtle">{h.fin_count} fins · {fmt(h.fin_height_m * 1e3, 0)} mm</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </Section>
  )
}

function HeatPathBars({ paths, total }: { paths: { label: string; heat_w: number; resistance_k_w: number | null }[]; total: number }) {
  return (
    <ul className="space-y-1.5">
      {[...paths].sort((a, b) => b.heat_w - a.heat_w).map((x) => (
        <li key={x.label} className="text-xs">
          <div className="flex justify-between gap-2"><span className="truncate text-fg-muted" title={x.label}>{x.label}</span>
            <span className="tabular-nums text-fg">{fmt(x.heat_w, 2)} W</span></div>
          <div className="mt-0.5 h-1 rounded-full bg-panel-2" aria-hidden>
            <div className="h-1 rounded-full bg-accent" style={{ width: `${Math.max(0, Math.min(100, (100 * x.heat_w) / (total || 1)))}%` }} />
          </div>
        </li>
      ))}
    </ul>
  )
}

function ConnectionsOf({ ref_ }: { ref_: string }) {
  const p = useWS((s) => s.project)!
  const select = useWS((s) => s.select)
  const list = p.connections.filter((c) => c.a === ref_ || c.b === ref_)
  return (
    <Section title="Thermal connections" actions={
      <Button size="sm" variant="ghost" icon={<Icon.Plus size={12} />} onClick={() => addConnection(ref_)}>Add</Button>}>
      {list.length === 0 ? <p className="text-xs text-fg-subtle">None. Without a connection, touching parts exchange no conduction heat.</p> : (
        <ul className="space-y-1">
          {list.map((cn) => (
            <li key={cn.id}>
              <button onClick={() => select({ type: 'connection', id: cn.id })} className="flex w-full items-center gap-2 rounded-xs px-1.5 py-1 text-left text-xs hover:bg-panel-2">
                <Icon.Link size={12} /><span className="truncate">{cn.name}</span>
                <span className="ml-auto text-fg-subtle">→ {refLabel(p, cn.a === ref_ ? cn.b : cn.a)}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </Section>
  )
}

// ---------------------------------------------------------------------------------------
function ConnectionInspector({ cn }: { cn: Connection }) {
  const p = useWS((s) => s.project)!
  const update = useWS((s) => s.update)
  const select = useWS((s) => s.select)
  const steady = useWS((s) => s.steady)
  const mats = useMaterials()
  const set = (fn: (x: Connection) => void) => update((d) => { const x = d.connections.find((k) => k.id === cn.id); if (x) fn(x) })
  const opts = nodeRefOptions(p)
  const m = cn.model
  const edge = steady?.result.status === 'converged' ? steady.result.edges.find((e) => e.id === `conn:${cn.id}`) : undefined
  const estR = m.type === 'resistance' || m.type === 'heat_pipe' ? m.resistance_k_w
    : m.layers.reduce((a, l) => { const mm = mats.find((x) => x.id === l.material_id); return a + (mm ? l.thickness_m / (mm.conductivity_w_mk * m.area_m2) : NaN) }, m.contact_resistance_m2k_w / m.area_m2)

  return (
    <div>
      <Section title="Connection" actions={
        <Button size="sm" variant="danger" icon={<Icon.Trash size={12} />} onClick={() => { update((d) => { d.connections = d.connections.filter((x) => x.id !== cn.id) }); select({ type: 'none' }) }}>Delete</Button>}>
        <TextField label="Name" value={cn.name} onCommit={(v) => set((x) => { x.name = v })} />
        <Select label="From (A)" value={cn.a} options={opts} onChange={(v) => set((x) => { x.a = v })} />
        <Select label="To (B)" value={cn.b} options={opts} onChange={(v) => set((x) => { x.b = v })} />
        {cn.a === cn.b && <p role="alert" className="text-xs text-danger">Both ends reference the same node.</p>}
      </Section>
      <Section title="Model">
        <Select label="Type" value={m.type}
          options={[{ value: 'resistance', label: 'Known thermal resistance' }, { value: 'layers', label: 'Conduction layers (series) + contact' },
            { value: 'heat_pipe', label: 'Heat pipe (vendor R + transport limit)' }]}
          onChange={(v) => set((x) => {
            const r = Number.isFinite(estR) && estR > 0 ? +estR.toPrecision(4) : 1
            x.model = v === 'resistance' ? { type: 'resistance', resistance_k_w: r, note: '' }
              : v === 'heat_pipe' ? { type: 'heat_pipe', resistance_k_w: m.type === 'heat_pipe' ? m.resistance_k_w : 0.5, max_heat_w: null, note: '' }
                : { type: 'layers', area_m2: 1e-4, layers: [{ material_id: 'tim-pad', thickness_m: 5e-4 }], contact_resistance_m2k_w: 0 }
          })} />
        {m.type === 'heat_pipe' ? (
          <>
            <NumberField label="End-to-end resistance R" unit={U.KperW} value={m.resistance_k_w} min={0} minExclusive digits={4}
              hint="Vendor value for the pipe incl. evaporator and condenser interfaces, at the intended orientation."
              onCommit={(v) => set((x) => { if (x.model.type === 'heat_pipe') x.model.resistance_k_w = v! })} />
            <NumberField label="Transport limit Q_max" unit={U.W} value={m.max_heat_w} min={0} minExclusive digits={2} allowEmpty placeholder="not given"
              hint="Above Q_max the pipe dries out and R rises sharply; results beyond it are flagged invalid."
              onCommit={(v) => set((x) => { if (x.model.type === 'heat_pipe') x.model.max_heat_w = v })} />
            {m.max_heat_w === null && <p className="flex gap-1.5 text-xs text-warn"><span className="mt-px shrink-0"><Icon.Warn size={12} /></span>Without Q_max, dry-out cannot be checked.</p>}
            <p className="text-xs text-fg-subtle">Modelled as a constant resistance: the pipe's temperature and orientation dependence are not modelled.</p>
            <TextField label="Source / note" value={m.note || '—'} onCommit={(v) => set((x) => { if (x.model.type === 'heat_pipe') x.model.note = v })} />
          </>
        ) : m.type === 'resistance' ? (
          <>
            <NumberField label="Resistance R" unit={U.KperW} value={m.resistance_k_w} min={0} minExclusive digits={4}
              hint="Zero resistance is not allowed: it would force equal temperatures."
              onCommit={(v) => set((x) => { if (x.model.type === 'resistance') x.model.resistance_k_w = v! })} />
            <TextField label="Source / note" value={m.note || '—'} onCommit={(v) => set((x) => { if (x.model.type === 'resistance') x.model.note = v })} />
          </>
        ) : (
          <>
            <NumberField label="Conduction area A" unit={U.mm2} value={m.area_m2} min={0} minExclusive digits={2}
              onCommit={(v) => set((x) => { if (x.model.type === 'layers') x.model.area_m2 = v! })} />
            {m.layers.map((l, i) => (
              <div key={i} className="rounded-xs border border-line p-2 space-y-2">
                <div className="flex items-center justify-between"><span className="text-xs text-fg-muted">Layer {i + 1}</span>
                  <Button size="sm" variant="ghost" aria-label={`Remove layer ${i + 1}`} icon={<Icon.Close size={11} />}
                    onClick={() => set((x) => { if (x.model.type === 'layers') x.model.layers.splice(i, 1) })} /></div>
                <Select ariaLabel={`Layer ${i + 1} material`} value={l.material_id} options={materialOptions(mats)}
                  onChange={(v) => set((x) => { if (x.model.type === 'layers') x.model.layers[i].material_id = v })} />
                <NumberField label="Thickness" unit={U.mm} value={l.thickness_m} min={0} minExclusive digits={3} step={0.1}
                  onCommit={(v) => set((x) => { if (x.model.type === 'layers') x.model.layers[i].thickness_m = v! })} />
              </div>
            ))}
            <Button size="sm" icon={<Icon.Plus size={12} />} onClick={() => set((x) => { if (x.model.type === 'layers') x.model.layers.push({ material_id: 'al-6061-t6', thickness_m: 1e-3 }) })}>Add layer</Button>
            <NumberField label="Total contact resistance R″c" unit={U.m2KW} value={m.contact_resistance_m2k_w} min={0} digits={6}
              hint="Areal resistance of all interfaces combined (added in series)."
              onCommit={(v) => set((x) => { if (x.model.type === 'layers') x.model.contact_resistance_m2k_w = v! })} />
          </>
        )}
        <ReadOnly label="Resistance at 300 K (estimate)" value={fmtSig(estR, 4)} unit="K/W" />
      </Section>
      {edge && (
        <Section title="Results · calculated">
          <ReadOnly label="Resistance (solved state)" value={fmtSig(edge.resistance_k_w, 4)} unit="K/W" />
          <ReadOnly label={`Heat flow ${refLabel(p, cn.a)} → ${refLabel(p, cn.b)}`} value={fmt(edge.heat_flow_w, 3)} unit="W" />
          <ReadOnly label="Temperature difference" value={fmt(edge.delta_t_k, 2)} unit="K" />
          {m.type === 'heat_pipe' && m.max_heat_w !== null && (
            <ReadOnly label="Share of transport limit" value={fmt((100 * Math.abs(edge.heat_flow_w)) / m.max_heat_w, 0)} unit="%"
              tone={Math.abs(edge.heat_flow_w) > m.max_heat_w ? 'danger' : Math.abs(edge.heat_flow_w) > 0.8 * m.max_heat_w ? 'warn' : 'ok'} />
          )}
        </Section>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------------------
function MaterialInspector({ id }: { id: string }) {
  const mats = useMaterials()
  const update = useWS((s) => s.update)
  const select = useWS((s) => s.select)
  const p = useWS((s) => s.project)!
  const m = mats.find((x) => x.id === id)
  if (!m) return <Empty title="Material not found" />
  const custom = m.basis === 'user'
  const inUse = [p.enclosure.material_id, ...p.components.map((c) => c.material_id),
    ...p.connections.flatMap((c) => (c.model.type === 'layers' ? c.model.layers.map((l) => l.material_id) : [])),
    ...p.heat_sinks.flatMap((h) => [h.material_id, h.interface.material_id ?? ''])].includes(m.id)
  const set = (fn: (x: Material) => void) => update((d) => { const x = d.custom_materials.find((k) => k.id === id); if (x) fn(x) })
  if (!custom) {
    return (
      <div>
        <Section title={m.name}>
          <span className={`inline-block rounded-xs px-1.5 py-0.5 text-[11px] font-semibold ${m.basis === 'reference' ? 'bg-[#16302a] text-ok' : 'bg-[#33291a] text-warn'}`}>
            {m.basis === 'reference' ? 'Handbook reference value' : 'Typical illustrative value'}</span>
          <ReadOnly label="Thermal conductivity k" value={fmtSig(m.conductivity_w_mk, 4)} unit="W/m·K" />
          <ReadOnly label="Density ρ" value={fmtSig(m.density_kg_m3, 4)} unit="kg/m³" />
          <ReadOnly label="Specific heat cp" value={fmtSig(m.specific_heat_j_kgk, 4)} unit="J/kg·K" />
          <ReadOnly label="Emissivity ε" value={m.emissivity === null ? 'not specified' : String(m.emissivity)} />
          <ReadOnly label="Diffusivity α = k/ρcp" value={fmtSig(m.conductivity_w_mk / (m.density_kg_m3 * m.specific_heat_j_kgk), 3)} unit="m²/s" />
        </Section>
        {m.conductivity_table && (
          <Section title="k(T) · used by the solver">
            <table className="w-full text-xs tabular-nums"><thead><tr className="text-fg-muted"><th className="text-left font-normal">T (°C)</th><th className="text-right font-normal">k (W/m·K)</th></tr></thead>
              <tbody>{m.conductivity_table.map(([T, k]) => <tr key={T}><td>{fmt(T - C0, 0)}</td><td className="text-right">{k}</td></tr>)}</tbody></table>
          </Section>
        )}
        <Section title="Source"><p className="text-xs text-fg-muted">{m.source}</p></Section>
      </div>
    )
  }
  return (
    <div>
      <Section title="Custom material" actions={
        <Button size="sm" variant="danger" disabled={inUse} title={inUse ? 'In use by this project' : undefined} icon={<Icon.Trash size={12} />}
          onClick={() => { update((d) => { d.custom_materials = d.custom_materials.filter((x) => x.id !== id) }); select({ type: 'none' }) }}>Delete</Button>}>
        <TextField label="Name" value={m.name} onCommit={(v) => set((x) => { x.name = v })} />
        <NumberField label="Thermal conductivity k" unit={U.kWmK} value={m.conductivity_w_mk} min={0} minExclusive digits={4} onCommit={(v) => set((x) => { x.conductivity_w_mk = v! })} />
        <NumberField label="Density ρ" unit={U.kgm3} value={m.density_kg_m3} min={0} minExclusive digits={2} onCommit={(v) => set((x) => { x.density_kg_m3 = v! })} />
        <NumberField label="Specific heat cp" unit={U.JkgK} value={m.specific_heat_j_kgk} min={0} minExclusive digits={2} onCommit={(v) => set((x) => { x.specific_heat_j_kgk = v! })} />
        <NumberField label="Emissivity ε" unit={U.none} value={m.emissivity} min={0} max={1} digits={3} allowEmpty placeholder="not specified" onCommit={(v) => set((x) => { x.emissivity = v })} />
        <TextField label="Source / reference" value={m.source} onCommit={(v) => set((x) => { x.source = v })} />
      </Section>
    </div>
  )
}

// ---------------------------------------------------------------------------------------
// Commands (shared with keyboard shortcuts and the library)
// ---------------------------------------------------------------------------------------
export function deleteComponent(id: string) {
  useWS.getState().update((d) => {
    const sinks = new Set(d.heat_sinks.filter((h) => h.mount === `component:${id}`).map((h) => `heatsink:${h.id}`))
    d.components = d.components.filter((c) => c.id !== id)
    d.heat_sinks = d.heat_sinks.filter((h) => h.mount !== `component:${id}`)
    d.connections = d.connections.filter((cn) => cn.a !== `component:${id}` && cn.b !== `component:${id}` && !sinks.has(cn.a) && !sinks.has(cn.b))
    delete d.transient.power_schedules[id]
  })
}

export function duplicateComponent(id: string) {
  const s = useWS.getState()
  const src = s.project?.components.find((c) => c.id === id)
  if (!src || !s.project) return
  const t = s.project.enclosure.wall_thickness_m
  const cavX = s.project.enclosure.size_m.x - 2 * t
  const nid = newId('cmp')
  s.update((d) => {
    const copy = structuredClone(src)
    copy.id = nid
    copy.name = `${src.name} copy`
    copy.position_m.x = Math.min(src.position_m.x + src.size_m.x + 0.002, cavX - src.size_m.x)
    d.components.push(copy)
  })
  s.select({ type: 'component', id: nid })
}

export function addConnection(from?: string) {
  const s = useWS.getState()
  const p = s.project
  if (!p) return
  const a = from ?? (p.components[0] ? `component:${p.components[0].id}` : 'air')
  const b = a === 'wall:bottom' ? 'air' : 'wall:bottom'
  const id = newId('conn')
  s.update((d) => { d.connections.push({ id, name: 'New thermal connection', a, b, model: { type: 'resistance', resistance_k_w: 1, note: 'User estimate' } }) })
  s.select({ type: 'connection', id })
}
