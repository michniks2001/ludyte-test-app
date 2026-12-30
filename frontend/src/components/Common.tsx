import { useEffect, useRef } from 'react'
import { Link } from 'react-router-dom'
import {
  AlertCircle,
  ArrowUpRight,
  CheckCircle2,
  ChevronRight,
  LoaderCircle,
  X,
} from 'lucide-react'
import { stateLabel, interrupted, type Status, type Brief } from '../types/campaign'

export function Spinner() {
  return <LoaderCircle className="animate-spin" aria-hidden="true" size={17} />
}
export function Loading() {
  return (
    <div role="status" className="center gap-2 muted py-12">
      <Spinner />
      Loading…
    </div>
  )
}
export function Problem({ message, retry }: { message: string; retry?: () => void }) {
  return (
    <div className="problem" role="alert">
      <AlertCircle size={17} />
      <div>
        {message}{' '}
        {retry && (
          <button className="underline" onClick={retry}>
            Refresh
          </button>
        )}
      </div>
    </div>
  )
}
export function State({ c }: { c: Status }) {
  return (
    <span className={'state ' + (interrupted(c) ? 'paused' : c.status)}>
      {c.status === 'completed' ? <CheckCircle2 size={15} /> : <i />}
      {stateLabel(c)}
    </span>
  )
}
export function Crumb({ name }: { name: string }) {
  return (
    <nav aria-label="Breadcrumb" className="crumb">
      <Link to="/">Campaign library</Link>
      <ChevronRight size={14} />
      <span className="truncate">{name}</span>
    </nav>
  )
}
export function TaskLink({ url }: { url?: string | null }) {
  return url?.startsWith('https://') ? (
    <a className="text-link" href={url} target="_blank" rel="noreferrer">
      Ludyte Task <ArrowUpRight size={15} />
    </a>
  ) : null
}
export function dateText(date: string) {
  return new Date(date).toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  })
}
export function audioLabel(b: Brief) {
  return b.audio_policy === 'no_audio' ? 'Silent' : 'With audio'
}
export function ratioStyle(ratio: string, max: number) {
  const [w, h] = ratio.split(':').map(Number)
  return { aspectRatio: w + '/' + h, width: max * Math.min(1, w / h) }
}

export function Confirmation({
  action,
  b,
  close,
  confirm,
}: {
  action: 'generate' | 'cancel'
  b: Brief
  close: () => void
  confirm: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const node = dialog.current!
    node.showModal()
    return () => node.close()
  }, [])
  const start = action === 'generate'
  return (
    <dialog
      ref={dialog}
      aria-labelledby="confirm-title"
      aria-describedby="warning"
      onCancel={close}
    >
      <div className="flex justify-between items-center gap-4">
        <h2 id="confirm-title">{start ? 'Generate video?' : 'Request cancellation?'}</h2>
        <button className="icon" aria-label="Close dialog" onClick={close}>
          <X />
        </button>
      </div>
      <p className="my-4">{b.campaign_name}</p>
      <p className="muted">
        {b.platform} · {b.duration_seconds}s · {b.aspect_ratio} · {audioLabel(b)}
      </p>
      <p id="warning" className="my-5">
        {start
          ? 'Generating one video may use Ludyte credits. This campaign can only be generated once.'
          : 'Cancellation is best effort. Ludyte may already be processing this video.'}
      </p>
      <div className="flex flex-wrap gap-2 justify-end">
        <button className="btn" onClick={close}>
          {start ? 'Go back' : 'Keep generating'}
        </button>
        <button className={'btn ' + (start ? 'primary' : 'danger')} onClick={confirm}>
          {start ? 'Confirm generation' : 'Confirm cancellation'}
        </button>
      </div>
    </dialog>
  )
}
