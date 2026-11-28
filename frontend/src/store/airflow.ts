import { useEffect, useState } from 'react'
import { api } from '../api/client'
import type { AirflowAnalysis } from '../types/results'
import { useWS } from './workspace'

export interface AirflowState { data: AirflowAnalysis | null; loading: boolean; error: string | null }

/** Live fan operating point for the current (possibly unsaved) document, debounced.
 *  Recomputed only when inputs that affect the flow path change. */
export function useAirflow(enabled = true): AirflowState {
  const key = useWS((s) => {
    const p = s.project
    if (!p) return ''
    return JSON.stringify([p.fans, p.vents, p.airflow, p.environment.ambient_temperature_k, p.environment.pressure_pa, p.enclosure.size_m, p.enclosure.wall_thickness_m])
  })
  const [st, setSt] = useState<AirflowState>({ data: null, loading: false, error: null })
  useEffect(() => {
    if (!enabled || !key) return
    let alive = true
    setSt((s) => ({ ...s, loading: true }))
    const h = window.setTimeout(() => {
      const p = useWS.getState().project
      if (!p) return
      api.airflow(p)
        .then((data) => { if (alive) setSt({ data, loading: false, error: null }) })
        .catch((e: unknown) => {
          if (!alive) return
          const msg = e instanceof Error ? e.message : String(e)
          setSt({ data: null, loading: false, error: msg.includes('422') || msg.includes('Request failed (422)') ? 'Some inputs are not valid yet; fix the highlighted fields.' : msg })
        })
    }, 250)
    return () => { alive = false; window.clearTimeout(h) }
  }, [key, enabled])
  return st
}
