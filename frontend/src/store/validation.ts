import { useEffect, useState } from 'react'
import { useWS } from './workspace'
import type { Issue } from '../types/results'

/** Live validation of the in-memory document against the engine's validator (debounced). */
export function useValidation(): { issues: Issue[]; pending: boolean; error: string | null } {
  const project = useWS((s) => s.project)
  const revision = useWS((s) => s.revision)
  const [state, setState] = useState<{ issues: Issue[]; pending: boolean; error: string | null }>({ issues: [], pending: true, error: null })
  useEffect(() => {
    if (!project) return
    let cancelled = false
    setState((s) => ({ ...s, pending: true }))
    const h = setTimeout(async () => {
      try {
        const res = await fetch('/api/validate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(project) })
        if (!res.ok) {
          const body = await res.json().catch(() => null)
          const detail = Array.isArray(body?.detail) ? body.detail.map((d: { loc: string[]; msg: string }) => `${d.loc.slice(1).join('.')}: ${d.msg}`).join('; ') : 'Schema validation failed'
          if (!cancelled) setState({ issues: [{ severity: 'error', code: 'schema', message: detail, path: null, refs: [] }], pending: false, error: null })
          return
        }
        const issues = (await res.json()) as Issue[]
        if (!cancelled) setState({ issues, pending: false, error: null })
      } catch {
        if (!cancelled) setState({ issues: [], pending: false, error: 'Validation service unreachable' })
      }
    }, 350)
    return () => { cancelled = true; clearTimeout(h) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [revision, project?.id])
  return state
}
