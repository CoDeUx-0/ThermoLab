import { useEffect, useState } from 'react'
import { Projects } from './pages/Projects'
import { Workspace } from './pages/Workspace'

function useHashRoute() {
  const [hash, setHash] = useState(location.hash)
  useEffect(() => {
    const h = () => setHash(location.hash)
    window.addEventListener('hashchange', h)
    return () => window.removeEventListener('hashchange', h)
  }, [])
  return hash
}

export default function App() {
  const hash = useHashRoute()
  const m = hash.match(/^#\/p\/(\w+)(?:\/(design|simulate|analyze))?/)
  return m ? <Workspace key={m[1]} id={m[1]} initialMode={m[2] as 'design' | 'simulate' | 'analyze' | undefined} /> : <Projects />
}
