import { useEffect, useState } from 'react'
import { Link, Route, Routes, useLocation, useParams } from 'react-router-dom'
import {
  CircleCheck,
  FilePenLine,
  Layers,
  Loader,
  MessageSquareText,
  Plus,
  Server,
} from 'lucide-react'
import { api } from './lib/api'
import CampaignLibrary from './pages/CampaignLibrary'
import CampaignBuilder from './pages/CampaignBuilder'
import CampaignWorkspace from './pages/CampaignWorkspace'

const links = [
  ['', 'All campaigns', Layers],
  ['draft', 'Drafts', FilePenLine],
  ['active', 'In progress', Loader],
  ['awaiting_input', 'Needs input', MessageSquareText],
  ['completed', 'Completed', CircleCheck],
] as const

function Connection() {
  const [online, set] = useState<boolean>()
  useEffect(() => {
    const controller = new AbortController()
    const check = () =>
      api
        .health(controller.signal)
        .then((data) => set(data.status === 'ok'))
        .catch(() => set(false))
    void check()
    const timer = setInterval(check, 30000)
    return () => {
      controller.abort()
      clearInterval(timer)
    }
  }, [])
  return (
    <div className="connection">
      <Server size={17} /> Local backend{' '}
      <span className={online ? 'online' : ''}>
        {online === undefined ? 'Checking…' : online ? 'Online' : 'Offline'}
      </span>
    </div>
  )
}
function WorkspaceRoute() {
  const { campaignId } = useParams()
  return <CampaignWorkspace key={campaignId} id={campaignId!} />
}
export default function App() {
  const { pathname, search } = useLocation()
  const filter = new URLSearchParams(search).get('status') || ''
  useEffect(() => {
    window.scrollTo(0, 0)
    document.title =
      (pathname === '/'
        ? 'Campaign library'
        : pathname === '/campaigns/new'
          ? 'New campaign'
          : 'Campaign workspace') + ' · Campaign Studio'
    if (document.activeElement !== document.body)
      document.getElementById('main')?.focus({ preventScroll: true })
  }, [pathname])
  return (
    <>
      <a href="#main" className="skip">
        Skip to content
      </a>
      <aside className="rail">
        <Link to="/" className="logo" translate="no" aria-label="Campaign Studio home">
          <img src="/mark.svg" alt="" width="32" height="32" />
          Campaign Studio
        </Link>
        <Link to="/campaigns/new" className="btn primary new">
          <Plus size={18} />
          New campaign
        </Link>
        <nav aria-label="Campaigns">
          <div className="kicker">Library</div>
          {links.map(([key, text, Icon]) => (
            <Link
              key={key}
              to={key ? '/?status=' + key : '/'}
              aria-current={pathname === '/' && filter === key ? 'page' : undefined}
            >
              <Icon size={18} />
              {text}
            </Link>
          ))}
        </nav>
        <Connection />
      </aside>
      <main id="main" tabIndex={-1}>
        <Routes>
          <Route path="/" element={<CampaignLibrary />} />
          <Route path="/campaigns/new" element={<CampaignBuilder />} />
          <Route path="/campaigns/:campaignId" element={<WorkspaceRoute />} />
          <Route path="*" element={<Link to="/">Page not found. Go to library</Link>} />
        </Routes>
      </main>
    </>
  )
}
