import { useEffect, useId, useRef, useState, type ReactNode, type ButtonHTMLAttributes } from 'react'
import type { UnitDef } from '../lib/units'
import type { LimitStatus } from '../types/results'

// ---------------------------------------------------------------------------------------
// Button
// ---------------------------------------------------------------------------------------
type BtnVariant = 'primary' | 'default' | 'ghost' | 'danger'
const BTN: Record<BtnVariant, string> = {
  primary: 'bg-accent-strong text-white hover:bg-[#2a63cc] active:bg-[#2559bb] border border-transparent',
  default: 'bg-panel-2 text-fg border border-line-strong hover:bg-raised active:bg-[#2a303a]',
  ghost: 'bg-transparent text-fg-muted border border-transparent hover:bg-panel-2 hover:text-fg active:bg-raised',
  danger: 'bg-transparent text-danger border border-line-strong hover:bg-[#2a1a1c] active:bg-[#331c1f]',
}

export function Button({
  variant = 'default', size = 'md', loading, icon, children, className = '', disabled, ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: BtnVariant; size?: 'sm' | 'md'; loading?: boolean; icon?: ReactNode
}) {
  const sz = size === 'sm' ? 'h-6 px-2 text-xs gap-1' : 'h-7 px-2.5 text-sm gap-1.5'
  return (
    <button
      {...rest}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      className={`inline-flex items-center justify-center rounded-xs font-medium whitespace-nowrap select-none transition-colors
        disabled:opacity-40 disabled:pointer-events-none ${sz} ${BTN[variant]} ${className}`}
    >
      {loading ? <Spinner /> : icon}
      {children}
    </button>
  )
}

export function IconButton({ label, children, active, className = '', ...rest }:
  ButtonHTMLAttributes<HTMLButtonElement> & { label: string; active?: boolean }) {
  return (
    <button
      {...rest}
      aria-label={label}
      title={rest.title ?? label}
      aria-pressed={active}
      className={`inline-flex items-center justify-center h-7 w-7 rounded-xs transition-colors disabled:opacity-40 disabled:pointer-events-none
        ${active ? 'bg-raised text-fg' : 'text-fg-muted hover:bg-panel-2 hover:text-fg active:bg-raised'} ${className}`}
    >
      {children}
    </button>
  )
}

export function Spinner({ size = 12 }: { size?: number }) {
  return (
    <svg className="spin" width={size} height={size} viewBox="0 0 16 16" aria-hidden>
      <circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" strokeOpacity="0.25" strokeWidth="2" />
      <path d="M14 8a6 6 0 0 0-6-6" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
    </svg>
  )
}

// ---------------------------------------------------------------------------------------
// Fields
// ---------------------------------------------------------------------------------------
function trimNum(v: number, digits: number): string {
  if (!Number.isFinite(v)) return ''
  const s = v.toFixed(digits)
  return s.includes('.') ? s.replace(/\.?0+$/, '') : s
}

export function NumberField({
  label, value, unit, onCommit, min, max, minExclusive, digits = 3, step = 1, allowEmpty = false,
  placeholder, hint, disabled, validate, inline = false, ariaLabel,
}: {
  label?: string
  value: number | null
  unit: UnitDef
  onCommit: (si: number | null) => void
  min?: number // display units
  max?: number
  minExclusive?: boolean
  digits?: number
  step?: number
  allowEmpty?: boolean
  placeholder?: string
  hint?: string
  disabled?: boolean
  validate?: (display: number) => string | null
  inline?: boolean
  ariaLabel?: string
}) {
  const id = useId()
  const display = value === null ? '' : trimNum(unit.toDisplay(value), digits)
  const [text, setText] = useState(display)
  const [error, setError] = useState<string | null>(null)
  const focused = useRef(false)

  useEffect(() => {
    if (!focused.current) { setText(display); setError(null) }
  }, [display])

  const check = (t: string): { ok: boolean; v: number | null; msg?: string } => {
    if (t.trim() === '') return allowEmpty ? { ok: true, v: null } : { ok: false, v: null, msg: 'A value is required' }
    const v = Number(t.replace(',', '.'))
    if (!Number.isFinite(v)) return { ok: false, v: null, msg: 'Enter a number' }
    if (min !== undefined && (minExclusive ? v <= min : v < min))
      return { ok: false, v, msg: `Must be ${minExclusive ? '>' : '≥'} ${min}${unit.label ? ' ' + unit.label : ''}` }
    if (max !== undefined && v > max) return { ok: false, v, msg: `Must be ≤ ${max}${unit.label ? ' ' + unit.label : ''}` }
    const custom = validate?.(v)
    if (custom) return { ok: false, v, msg: custom }
    return { ok: true, v }
  }

  const commit = () => {
    const r = check(text)
    if (!r.ok) { setError(r.msg ?? 'Invalid'); return }
    setError(null)
    const si = r.v === null ? null : unit.fromDisplay(r.v)
    if (si !== value) onCommit(si)
  }

  const onKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') { commit(); (e.target as HTMLInputElement).select() }
    else if (e.key === 'Escape') { setText(display); setError(null) }
    else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
      e.preventDefault()
      const cur = Number(text) || 0
      const d = (e.shiftKey ? 10 : 1) * step * (e.key === 'ArrowUp' ? 1 : -1)
      const nt = trimNum(cur + d, digits)
      setText(nt)
      const r = check(nt)
      if (r.ok && r.v !== null) { setError(null); onCommit(unit.fromDisplay(r.v)) } else setError(r.msg ?? null)
    }
  }

  const input = (
    <div className={`flex items-center h-7 rounded-xs border bg-panel-2 focus-within:border-accent
      ${error ? 'border-danger' : 'border-line-strong hover:border-[#454c59]'} ${disabled ? 'opacity-40' : ''}`}>
      <input
        id={id}
        type="text"
        inputMode="decimal"
        disabled={disabled}
        value={text}
        placeholder={placeholder}
        aria-label={ariaLabel ?? label}
        aria-invalid={!!error}
        aria-describedby={error ? `${id}-err` : hint ? `${id}-hint` : undefined}
        onFocus={(e) => { focused.current = true; e.target.select() }}
        onBlur={() => { focused.current = false; commit() }}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={onKey}
        className="min-w-0 flex-1 bg-transparent px-2 text-sm text-fg outline-none tabular-nums placeholder:text-fg-subtle"
        style={{ outline: 'none' }}
      />
      {unit.label && <span className="pr-2 text-xs text-fg-muted select-none">{unit.label}</span>}
    </div>
  )
  if (inline) return <div className="min-w-0">{input}{error && <p id={`${id}-err`} role="alert" className="mt-0.5 text-xs text-danger">{error}</p>}</div>
  return (
    <div className="min-w-0">
      {label && <label htmlFor={id} className="block mb-1 text-xs text-fg-muted">{label}</label>}
      {input}
      {error ? <p id={`${id}-err`} role="alert" className="mt-1 text-xs text-danger">{error}</p>
        : hint ? <p id={`${id}-hint`} className="mt-1 text-xs text-fg-subtle">{hint}</p> : null}
    </div>
  )
}

export function TextField({ label, value, onCommit, placeholder, ariaLabel }: {
  label?: string; value: string; onCommit: (v: string) => void; placeholder?: string; ariaLabel?: string
}) {
  const id = useId()
  const [text, setText] = useState(value)
  useEffect(() => setText(value), [value])
  const commit = () => { if (text.trim() && text !== value) onCommit(text.trim()); else setText(value) }
  return (
    <div className="min-w-0">
      {label && <label htmlFor={id} className="block mb-1 text-xs text-fg-muted">{label}</label>}
      <input
        id={id} value={text} placeholder={placeholder} aria-label={ariaLabel ?? label}
        onChange={(e) => setText(e.target.value)} onBlur={commit}
        onKeyDown={(e) => { if (e.key === 'Enter') commit(); if (e.key === 'Escape') setText(value) }}
        className="w-full h-7 rounded-xs border border-line-strong bg-panel-2 px-2 text-sm text-fg hover:border-[#454c59] focus:border-accent outline-none"
        style={{ outline: 'none' }}
      />
    </div>
  )
}

export function Select<T extends string>({ label, value, options, onChange, ariaLabel, disabled }: {
  label?: string; value: T; options: { value: T; label: string; group?: string }[]; onChange: (v: T) => void
  ariaLabel?: string; disabled?: boolean
}) {
  const id = useId()
  const groups = [...new Set(options.map((o) => o.group ?? ''))]
  return (
    <div className="min-w-0">
      {label && <label htmlFor={id} className="block mb-1 text-xs text-fg-muted">{label}</label>}
      <div className="relative">
        <select
          id={id} value={value} disabled={disabled} aria-label={ariaLabel ?? label}
          onChange={(e) => onChange(e.target.value as T)}
          className="w-full h-7 appearance-none rounded-xs border border-line-strong bg-panel-2 pl-2 pr-6 text-sm text-fg hover:border-[#454c59] focus:border-accent disabled:opacity-40"
        >
          {groups.length > 1
            ? groups.map((g) => (
              <optgroup key={g} label={g}>
                {options.filter((o) => (o.group ?? '') === g).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
              </optgroup>))
            : options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>
        <svg className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 text-fg-muted" width="8" height="8" viewBox="0 0 8 8" aria-hidden>
          <path d="M1 2.5 4 5.5 7 2.5" fill="none" stroke="currentColor" strokeWidth="1.3" />
        </svg>
      </div>
    </div>
  )
}

export function Toggle({ label, checked, onChange, disabled, hint }: {
  label: string; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean; hint?: string
}) {
  return (
    <label className={`flex items-start gap-2 text-sm ${disabled ? 'opacity-40' : 'cursor-pointer'}`}>
      <button
        type="button" role="switch" aria-checked={checked} disabled={disabled}
        onClick={() => onChange(!checked)}
        className={`mt-0.5 relative h-4 w-7 shrink-0 rounded-full border transition-colors
          ${checked ? 'bg-accent-strong border-accent-strong' : 'bg-panel-2 border-line-strong hover:border-[#454c59]'}`}
      >
        <span className={`absolute left-0 top-[1px] h-3 w-3 rounded-full bg-white transition-transform ${checked ? 'translate-x-[13px]' : 'translate-x-[1px]'}`} />
      </button>
      <span>
        <span className="text-fg">{label}</span>
        {hint && <span className="block text-xs text-fg-subtle">{hint}</span>}
      </span>
    </label>
  )
}

export function Segmented<T extends string>({ value, options, onChange, ariaLabel, size = 'md' }: {
  value: T; options: { value: T; label: string; title?: string }[]; onChange: (v: T) => void; ariaLabel: string; size?: 'sm' | 'md'
}) {
  return (
    <div role="radiogroup" aria-label={ariaLabel} className="inline-flex rounded-xs border border-line-strong bg-panel-2 p-[2px]">
      {options.map((o) => (
        <button
          key={o.value} role="radio" aria-checked={value === o.value} title={o.title}
          onClick={() => onChange(o.value)}
          className={`${size === 'sm' ? 'h-5 px-2 text-xs' : 'h-6 px-3 text-sm'} whitespace-nowrap rounded-[1px] font-medium transition-colors
            ${value === o.value ? 'bg-raised text-fg shadow-[inset_0_0_0_1px_#3d4450]' : 'text-fg-muted hover:text-fg'}`}
        >
          {o.label}
        </button>
      ))}
    </div>
  )
}

// ---------------------------------------------------------------------------------------
// Layout bits
// ---------------------------------------------------------------------------------------
export function PanelHeader({ title, children, id }: { title: string; children?: ReactNode; id?: string }) {
  return (
    <div className="flex h-8 shrink-0 items-center justify-between border-b border-line px-3">
      <h2 id={id} className="micro">{title}</h2>
      <div className="flex items-center gap-1">{children}</div>
    </div>
  )
}

export function Section({ title, children, actions }: { title: string; children: ReactNode; actions?: ReactNode }) {
  return (
    <section className="border-b border-line px-3 py-3">
      <div className="mb-2 flex items-center justify-between">
        <h3 className="micro">{title}</h3>
        {actions}
      </div>
      <div className="space-y-2.5">{children}</div>
    </section>
  )
}

export function Grid({ cols = 2, children }: { cols?: 2 | 3; children: ReactNode }) {
  return <div className={`grid gap-2 ${cols === 3 ? 'grid-cols-3' : 'grid-cols-2'}`}>{children}</div>
}

export function ReadOnly({ label, value, unit, tone }: { label: string; value: string; unit?: string; tone?: 'ok' | 'warn' | 'danger' }) {
  const c = tone === 'danger' ? 'text-danger' : tone === 'warn' ? 'text-warn' : tone === 'ok' ? 'text-ok' : 'text-fg'
  return (
    <div className="flex items-baseline justify-between gap-2 text-sm">
      <span className="text-fg-muted">{label}</span>
      <span className={`tabular-nums ${c}`}>{value}{unit && <span className="ml-1 text-xs text-fg-muted">{unit}</span>}</span>
    </div>
  )
}

const STATUS: Record<LimitStatus, { label: string; cls: string; dot: string }> = {
  ok: { label: 'Within limit', cls: 'text-ok', dot: 'bg-ok' },
  approaching: { label: 'Approaching limit', cls: 'text-warn', dot: 'bg-warn' },
  exceeded: { label: 'Exceeds limit', cls: 'text-danger', dot: 'bg-danger' },
  not_evaluated: { label: 'Not evaluated', cls: 'text-fg-muted', dot: 'bg-fg-subtle' },
  no_limit: { label: 'No limit set', cls: 'text-fg-subtle', dot: 'bg-line-strong' },
}

export function StatusChip({ status, compact }: { status: LimitStatus; compact?: boolean }) {
  const s = STATUS[status]
  return (
    <span className={`inline-flex items-center gap-1.5 text-xs ${s.cls}`}>
      {status === 'exceeded' ? <Icon.Warn size={11} /> : <span className={`h-1.5 w-1.5 rounded-full ${s.dot}`} aria-hidden />}
      {!compact && s.label}
      {compact && <span className="sr-only">{s.label}</span>}
    </span>
  )
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="flex h-full min-h-32 flex-col items-center justify-center gap-2 p-6 text-center">
      <p className="text-sm text-fg">{title}</p>
      {children && <div className="max-w-sm text-xs text-fg-muted">{children}</div>}
    </div>
  )
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="rounded-xs border border-line-strong bg-panel-2 px-1 font-mono text-[10px] text-fg-muted">{children}</kbd>
}

// ---------------------------------------------------------------------------------------
// Icons (16px grid, 1.5 stroke)
// ---------------------------------------------------------------------------------------
type IP = { size?: number }
const S = ({ size = 16, children }: IP & { children: ReactNode }) => (
  <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden>{children}</svg>
)

export const Icon = {
  Undo: (p: IP) => <S {...p}><path d="M5 3 2 6l3 3" /><path d="M2 6h8a4 4 0 0 1 0 8H7" /></S>,
  Redo: (p: IP) => <S {...p}><path d="m11 3 3 3-3 3" /><path d="M14 6H6a4 4 0 0 0 0 8h3" /></S>,
  Play: (p: IP) => <S {...p}><path d="M4.5 2.8v10.4L13 8z" fill="currentColor" stroke="none" /></S>,
  Pause: (p: IP) => <S {...p}><path d="M5 3v10M11 3v10" strokeWidth={2.2} /></S>,
  Wave: (p: IP) => <S {...p}><path d="M1.5 12c2-6 3.5-8 5-8s2 4 3.5 4 2.5-3 4.5-5" /></S>,
  Plus: (p: IP) => <S {...p}><path d="M8 3v10M3 8h10" /></S>,
  Trash: (p: IP) => <S {...p}><path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5" /></S>,
  Copy: (p: IP) => <S {...p}><rect x="5" y="5" width="8" height="8" rx="1" /><path d="M3 10.5V3h7.5" /></S>,
  Warn: (p: IP) => <S {...p}><path d="M8 2 1.5 13.5h13z" /><path d="M8 6.5v3M8 11.5v.01" /></S>,
  Info: (p: IP) => <S {...p}><circle cx="8" cy="8" r="6" /><path d="M8 7.5v3.5M8 5v.01" /></S>,
  Error: (p: IP) => <S {...p}><circle cx="8" cy="8" r="6" /><path d="m5.8 5.8 4.4 4.4M10.2 5.8l-4.4 4.4" /></S>,
  Check: (p: IP) => <S {...p}><path d="m3 8.5 3 3 7-7" /></S>,
  Search: (p: IP) => <S {...p}><circle cx="7" cy="7" r="4.5" /><path d="m10.5 10.5 3 3" /></S>,
  Export: (p: IP) => <S {...p}><path d="M8 2v8M5 5l3-3 3 3M3 10v3.5h10V10" /></S>,
  Report: (p: IP) => <S {...p}><path d="M4 1.5h5.5L12.5 4.5V14.5H4z" /><path d="M9.5 1.5v3h3M6 8h4.5M6 10.5h4.5" /></S>,
  Archive: (p: IP) => <S {...p}><rect x="2" y="3" width="12" height="3" /><path d="M3 6v7.5h10V6M6.5 9h3" /></S>,
  Grid: (p: IP) => <S {...p}><path d="M2 5.5h12M2 10.5h12M5.5 2v12M10.5 2v12" /></S>,
  Magnet: (p: IP) => <S {...p}><path d="M3.5 2v6a4.5 4.5 0 0 0 9 0V2M3.5 5h3M9.5 5h3M6.5 2v6a1.5 1.5 0 0 0 3 0V2" /></S>,
  Fit: (p: IP) => <S {...p}><path d="M2 5.5V2h3.5M10.5 2H14v3.5M14 10.5V14h-3.5M5.5 14H2v-3.5" /></S>,
  Link: (p: IP) => <S {...p}><path d="M6.5 9.5 9.5 6.5" /><path d="M7 4.5 8.5 3a2.5 2.5 0 0 1 3.5 3.5L10.5 8M9 11.5 7.5 13A2.5 2.5 0 0 1 4 9.5L5.5 8" /></S>,
  Fan: (p: IP) => <S {...p}><circle cx="8" cy="8" r="6" /><path d="M8 8c0-3 1.5-4 3-3.5M8 8c-3 0-4-1.5-3.5-3M8 8c0 3-1.5 4-3 3.5M8 8c3 0 4 1.5 3.5 3" /></S>,
  Box: (p: IP) => <S {...p}><path d="M8 1.8 14 5v6L8 14.2 2 11V5z" /><path d="M2 5l6 3.2L14 5M8 8.2v6" /></S>,
  Chip: (p: IP) => <S {...p}><rect x="4" y="4" width="8" height="8" rx="1" /><path d="M6 1.5V4M10 1.5V4M6 12v2.5M10 12v2.5M1.5 6H4M1.5 10H4M12 6h2.5M12 10h2.5" /></S>,
  Board: (p: IP) => <S {...p}><rect x="1.5" y="3" width="13" height="10" rx="1" /><path d="M4.5 6h3v3h-3zM10 6.5h2M10 9h2" /></S>,
  Bolt: (p: IP) => <S {...p}><path d="M9 1.5 3.5 9H8l-1 5.5L12.5 7H8z" /></S>,
  Battery: (p: IP) => <S {...p}><rect x="2" y="4.5" width="11" height="7" rx="1" /><path d="M13 7v2M5 6.5v3M7.5 6.5v3" /></S>,
  Sink: (p: IP) => <S {...p}><path d="M2 13.5h12M3.5 13.5V6M6 13.5V3M8.5 13.5V3M11 13.5V6M13.5 13.5V8" /></S>,
  Layers: (p: IP) => <S {...p}><path d="M8 2 14 5 8 8 2 5z" /><path d="m2 8 6 3 6-3M2 11l6 3 6-3" /></S>,
  Air: (p: IP) => <S {...p}><path d="M2 6h8a2 2 0 1 0-2-2M2 10h10a2 2 0 1 1-2 2" /></S>,
  Thermo: (p: IP) => <S {...p}><path d="M6.5 9.5V3a1.5 1.5 0 0 1 3 0v6.5a3 3 0 1 1-3 0z" /><path d="M8 7v4" /></S>,
  Close: (p: IP) => <S {...p}><path d="m4 4 8 8M12 4l-8 8" /></S>,
  Chevron: (p: IP) => <S {...p}><path d="m6 4 4 4-4 4" /></S>,
  Panel: (p: IP) => <S {...p}><rect x="2" y="2.5" width="12" height="11" rx="1" /><path d="M2 10h12" /></S>,
  Back: (p: IP) => <S {...p}><path d="M10 3 5 8l5 5" /></S>,
  Tag: (p: IP) => <S {...p}><path d="M2 2.5h5.5L14 9l-5 5-6.5-6.5z" /><circle cx="5.5" cy="5.5" r="1" /></S>,
  Vent: (p: IP) => <S {...p}><rect x="2" y="3" width="12" height="10" rx="1" /><path d="M4.5 6h7M4.5 8h7M4.5 10h7" /></S>,
  Eye: (p: IP) => <S {...p}><path d="M1.5 8S4 3.5 8 3.5 14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8z" /><circle cx="8" cy="8" r="2" /></S>,
}

export const KIND_ICON: Record<string, (p: IP) => ReactNode> = {
  cpu: Icon.Chip, gpu: Icon.Chip, vrm: Icon.Bolt, transistor: Icon.Bolt, battery: Icon.Battery,
  pcb: Icon.Board, heatsink: Icon.Sink, generic: Icon.Box,
}
