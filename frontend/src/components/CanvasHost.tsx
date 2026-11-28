import { Component as ReactComponent, lazy, Suspense, type ReactNode } from 'react'
import { useWS } from '../store/workspace'
import { Canvas2D } from './Canvas2D'
import { Button, Empty, Spinner } from './ui'

// three.js (~0.5 MB) is only downloaded when the 3D view is first opened.
const Viewport3D = lazy(() => import('./Viewport3D'))

class LoadBoundary extends ReactComponent<{ children: ReactNode }, { error: string | null }> {
  state = { error: null as string | null }
  static getDerivedStateFromError(e: unknown) { return { error: e instanceof Error ? e.message : String(e) } }
  render() {
    if (!this.state.error) return this.props.children
    return (
      <Empty title="The 3D view could not be loaded">
        <p>{this.state.error}</p>
        <div className="mt-3 flex justify-center gap-2">
          <Button onClick={() => this.setState({ error: null })}>Try again</Button>
          <Button variant="ghost" onClick={() => useWS.getState().setCanvasView('top')}>Use 2D views</Button>
        </div>
      </Empty>
    )
  }
}

/** Design / results canvas: 2D orthographic views or the 3D viewport (shared view choice). */
export function CanvasHost({ resultsMode = false }: { resultsMode?: boolean }) {
  const view = useWS((s) => s.canvasView)
  if (view !== '3d') return <Canvas2D resultsMode={resultsMode} />
  return (
    <LoadBoundary>
      <Suspense fallback={<div className="flex h-full items-center justify-center gap-2 bg-bg text-sm text-fg-muted" role="status"><Spinner />Loading 3D view…</div>}>
        <Viewport3D resultsMode={resultsMode} />
      </Suspense>
    </LoadBoundary>
  )
}
