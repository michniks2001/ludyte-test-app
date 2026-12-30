import { useEffect, useState } from 'react'
import { ArrowUpRight, RefreshCw } from 'lucide-react'
import { api, ApiError } from '../lib/api'
import type { Campaign, Result } from '../types/campaign'
import { Spinner, TaskLink } from './Common'

export function Player({
  campaign: c,
  featured = false,
}: {
  campaign: Campaign
  featured?: boolean
}) {
  const [result, setResult] = useState<Result>()
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [attempt, retry] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    setError('')
    setLoading(true)
    api
      .result(c.campaign_id, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return
        setResult(data)
        const ttl = data.url_expires_at ? Date.parse(data.url_expires_at) - Date.now() : Infinity
        if (!data.download_url?.startsWith('https://') || !(ttl > 0))
          setError('Video link unavailable. Try refreshing in 30 seconds.')
        else if (ttl < 2147483647) timer = window.setTimeout(() => retry((n) => n + 1), ttl + 100)
      })
      .catch((e) => {
        if (!controller.signal.aborted) {
          if (e instanceof ApiError && e.result) setResult(e.result)
          setError(e.message)
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [attempt, c.campaign_id])
  const link = !loading && !error && result?.download_url
  const [w, h] = c.brief.aspect_ratio.split(':').map(Number)
  return (
    <div className={'player ' + (featured ? 'featured' : '')}>
      <div className="stage">
        {link ? (
          <video
            src={link}
            controls
            playsInline
            preload="metadata"
            aria-label={c.brief.campaign_name}
            aria-description={c.brief.product_description}
            style={{
              aspectRatio: w + '/' + h,
              maxWidth: 'min(100%, calc(var(--screen) * ' + w / h + '))',
            }}
            onError={() =>
              setError('Video playback unavailable. Refresh the link or open the Task.')
            }
          />
        ) : loading ? (
          <div className="center gap-2" role="status">
            <Spinner />
            Loading video…
          </div>
        ) : (
          <div className="text-center p-4">
            <p role="alert">{error}</p>
            <button className="btn mt-4" onClick={() => retry((n) => n + 1)}>
              <RefreshCw size={15} />
              Refresh link
            </button>
          </div>
        )}
      </div>
      {(!featured || error) && (
        <div className="media-links">
          {result && (
            <details>
              <summary>Video details</summary>
              <p>
                {result.content_type} · Result {result.result_id}
              </p>
              {result.asset_id && <p>Asset {result.asset_id}</p>}
              {result.url_expires_at && link && (
                <p>Link expires {new Date(result.url_expires_at).toLocaleString()}</p>
              )}
            </details>
          )}
          {link && (
            <a className="btn" href={link} target="_blank" rel="noreferrer">
              Open video <ArrowUpRight size={16} />
            </a>
          )}
          {(!featured || error) && <TaskLink url={result?.task_url ?? c.task_url} />}
        </div>
      )}
    </div>
  )
}
