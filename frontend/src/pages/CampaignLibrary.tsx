import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  ArrowUpRight,
  ChevronRight,
  Clock3,
  FilePenLine,
  Film,
  ListFilter,
  MonitorPlay,
  Plus,
  Ratio,
  Search,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react'
import { api } from '../lib/api'
import { active, labels, interruptions, type Campaign } from '../types/campaign'
import { audioLabel, dateText, Loading, Problem, ratioStyle, State } from '../components/Common'
import { Player } from '../components/Player'

function Spotlight({ c }: { c: Campaign }) {
  const b = c.brief
  return (
    <section className="spot">
      <Player campaign={c} featured />
      <div className="spot-info">
        <div className="kicker flex items-center gap-2">
          <Film size={15} />
          Latest video
        </div>
        <h2>{b.campaign_name}</h2>
        <p className="muted">
          {b.brand_name} <span className="sep">/</span> {b.platform}
        </p>
        <div className="specs">
          <span>
            <Clock3 />
            {b.duration_seconds}s
          </span>
          <span>
            <Ratio />
            {b.aspect_ratio}
          </span>
          <span>
            {b.audio_policy === 'no_audio' ? <VolumeX /> : <Volume2 />}
            {audioLabel(b)}
          </span>
        </div>
        <Link className="btn" to={'/campaigns/' + c.campaign_id}>
          Open workspace <ArrowUpRight size={16} />
        </Link>
      </div>
    </section>
  )
}
export default function CampaignLibrary() {
  const [campaigns, set] = useState<Campaign[]>()
  const [error, fail] = useState('')
  const [retry, refresh] = useState(0)
  const [params, update] = useSearchParams()
  const query = params.get('q') || ''
  const status = params.get('status') || ''
  function filter(key: string, value: string) {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    update(next, { replace: true })
  }
  useEffect(() => {
    const ctrl = new AbortController()
    let timer: number
    async function read() {
      try {
        const rows = await api.list(ctrl.signal)
        if (ctrl.signal.aborted) return
        set(rows)
        fail('')
        if (rows.some(active)) timer = window.setTimeout(read, 5000)
      } catch (e) {
        if (!ctrl.signal.aborted) fail((e as Error).message)
      }
    }
    void read()
    return () => {
      ctrl.abort()
      clearTimeout(timer)
    }
  }, [retry])
  const rows = campaigns?.filter(
    (c) =>
      (!status ||
        (status === 'active' ? active(c) : c.status === status || c.monitoring === status)) &&
      [c.brief.brand_name, c.brief.campaign_name].some((v) =>
        v.toLowerCase().includes(query.trim().toLowerCase()),
      ),
  )
  const latest = campaigns?.find((c) => c.status === 'completed')
  return (
    <>
      <header className="page-title">
        <h1>Campaign library</h1>
      </header>
      {error && <Problem message={error} retry={() => refresh(retry + 1)} />}
      {!campaigns && !error && <Loading />}
      {latest && !status && <Spotlight key={latest.campaign_id} c={latest} />}
      {campaigns && campaigns.length === 0 ? (
        <div className="empty">
          <MonitorPlay />
          <h2>No campaigns yet</h2>
          <Link className="btn primary" to="/campaigns/new">
            <Plus size={16} />
            Create a campaign
          </Link>
        </div>
      ) : (
        rows && (
          <>
            <div className="tools">
              <h2>
                Campaigns <span>{rows.length}</span>
              </h2>
              <div className="search">
                <Search size={17} />
                <input
                  aria-label="Search campaigns or brands"
                  type="search"
                  name="q"
                  autoComplete="off"
                  placeholder="Search library…"
                  value={query}
                  onChange={(e) => filter('q', e.target.value)}
                />
                {query && (
                  <button
                    aria-label="Clear search"
                    className="icon"
                    onClick={() => filter('q', '')}
                  >
                    <X size={16} />
                  </button>
                )}
              </div>
              <div className="filter">
                <ListFilter size={17} />
                <select
                  name="status"
                  aria-label="Filter by status"
                  value={status}
                  onChange={(e) => filter('status', e.target.value)}
                >
                  <option value="">All statuses</option>
                  <option value="active">In progress</option>
                  {Object.entries({ ...labels, ...interruptions }).map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            {rows.length === 0 ? (
              <div className="empty">
                <h2>No matching campaigns</h2>
                <button className="btn" onClick={() => update({})}>
                  Clear filters
                </button>
              </div>
            ) : (
              <div className="history">
                <div className="entry columns" aria-hidden="true">
                  <span>Campaign</span>
                  <span>Platform</span>
                  <span>Format</span>
                  <span>Created</span>
                  <span>Status</span>
                </div>
                {rows.map((c) => (
                  <Link className="entry" key={c.campaign_id} to={'/campaigns/' + c.campaign_id}>
                    <div className="identity">
                      <div className="frame">
                        <div style={ratioStyle(c.brief.aspect_ratio, 36)}>
                          {c.status === 'draft' ? <FilePenLine size={13} /> : <Film size={13} />}
                        </div>
                      </div>
                      <div className="min-w-0">
                        <strong>{c.brief.campaign_name}</strong>
                        <span>{c.brief.brand_name}</span>
                      </div>
                    </div>
                    <span>{c.brief.platform}</span>
                    <span>
                      {c.brief.aspect_ratio} · {c.brief.duration_seconds}s
                    </span>
                    <span>{dateText(c.created_at)}</span>
                    <State c={c} />
                    <ChevronRight size={16} />
                  </Link>
                ))}
              </div>
            )}
          </>
        )
      )}
    </>
  )
}
