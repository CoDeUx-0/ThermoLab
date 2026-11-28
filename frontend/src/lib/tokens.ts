// Read design tokens (frontend/src/index.css @theme) at runtime for non-CSS renderers (WebGL).
const FALLBACK = {
  bg: '#0d0f12', panel: '#14171c', 'panel-2': '#1a1e24', raised: '#232831', line: '#262b33',
  'line-strong': '#363c47', fg: '#e7e9ed', 'fg-muted': '#a3aab6', 'fg-subtle': '#858d9b',
  accent: '#5b9bff', 'accent-strong': '#2f6fe0', ok: '#45c08f', warn: '#e8a640', danger: '#f06464', info: '#7fb2ff',
} as const

export type ColorToken = keyof typeof FALLBACK

export function token(name: ColorToken): string {
  if (typeof document === 'undefined') return FALLBACK[name]
  const v = getComputedStyle(document.documentElement).getPropertyValue(`--color-${name}`).trim()
  return v || FALLBACK[name]
}
