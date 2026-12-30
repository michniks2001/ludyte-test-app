import { useState } from 'react'
import {
  Clapperboard,
  Clock3,
  FileText,
  Film,
  Monitor,
  Ratio,
  RefreshCw,
  Volume2,
  VolumeX,
} from 'lucide-react'
import { api } from '../lib/api'
import { active, interrupted, labels } from '../types/campaign'
import { useCampaignStatus } from '../hooks/useCampaignStatus'
import {
  Confirmation,
  Crumb,
  State,
  Loading,
  Problem,
  TaskLink,
  Spinner,
  audioLabel,
  dateText,
} from '../components/Common'
import { Player } from '../components/Player'
import InteractionForm from '../components/InteractionForm'

export default function CampaignWorkspace({ id }: { id: string }) {
  const { campaign: c, error, pending, act, refresh } = useCampaignStatus(id)
  const [modal, show] = useState<'generate' | 'cancel'>()
  if (!c)
    return (
      <>
        <Crumb name="Workspace" />
        {error ? <Problem message={error} retry={refresh} /> : <Loading />}
      </>
    )
  const b = c.brief
  const paused = interrupted(c)
  const running = active(c)
  const question = c.pending_interaction
  const waiting = c.status === 'awaiting_input' && c.monitoring === 'idle'
  const canResume = !!(c.session_id && c.task_run_id)
  const canCancel = c.current_run_id && (waiting || (running && c.monitoring === 'monitoring'))
  const [w, h] = b.aspect_ratio.split(':').map(Number)
  return (
    <>
      <Crumb name="Workspace" />
      <header className="page-title">
        <div>
          <h1>{b.campaign_name}</h1>
          <p className="muted mt-2">
            {b.brand_name} <span className="sep">/</span> {dateText(c.created_at)}
          </p>
        </div>
        <div aria-live="polite">
          <State c={c} />
        </div>
      </header>
      <div className="workspace">
        <section className={'screening ' + (paused || waiting || running ? 'action-first' : '')}>
          {c.status === 'completed' ? (
            <Player campaign={c} />
          ) : (
            <div className="stage">
              <div
                className="outline-frame"
                style={{
                  aspectRatio: w + '/' + h,
                  width: 'min(90%, calc(var(--screen) * ' + (w / h) * 0.86 + '))',
                }}
              >
                <Film size={30} />
                <span>{b.aspect_ratio}</span>
              </div>
            </div>
          )}
          {c.status !== 'completed' && (
            <div className="controls">
              {error && <Problem message={error} retry={refresh} />}
              {c.error && <p role="status">{c.error.message}</p>}
              {paused ? (
                <div className="space-y-3">
                  <p className="muted">Last known state · {labels[c.status]}</p>
                  {canResume ? (
                    <>
                      <p>Check the existing Task without starting another video.</p>
                      <button
                        className="btn primary"
                        disabled={pending}
                        onClick={() => act(() => api.resume(id))}
                      >
                        <RefreshCw size={16} />
                        Resume monitoring
                      </button>
                    </>
                  ) : (
                    <p>Missing session or run ID. Check your existing Task in Ludyte.</p>
                  )}
                </div>
              ) : running ? (
                <div role="status">
                  <div className="flex justify-between gap-3">
                    <State c={c} />
                    {c.progress_percent != null && <span>{c.progress_percent}%</span>}
                  </div>
                  <progress
                    aria-label="Video generation"
                    max="100"
                    value={c.progress_percent ?? undefined}
                  />
                  {c.estimated_wait_seconds != null && (
                    <p className="note">Estimated wait · {c.estimated_wait_seconds}s</p>
                  )}
                </div>
              ) : null}
              {waiting && question && (
                <InteractionForm
                  key={question.interaction_id + ':' + question.revision}
                  q={question}
                  busy={pending}
                  send={(answer) => act(() => api.respond(id, question, answer))}
                />
              )}
              {waiting && !question && (
                <p>Continue in the Ludyte Task editor, then check for updates.</p>
              )}
              {pending && (
                <p role="status" className="flex gap-2">
                  <Spinner />
                  Checking campaign…
                </p>
              )}
              <div className="flex flex-wrap items-center gap-4 justify-between">
                {c.status === 'draft' && (
                  <button
                    className="btn primary grow"
                    disabled={pending || paused || !!error}
                    onClick={() => show('generate')}
                  >
                    <Clapperboard size={17} />
                    Generate video
                  </button>
                )}
                {canCancel && (
                  <button className="btn" disabled={pending} onClick={() => show('cancel')}>
                    Cancel generation
                  </button>
                )}
                {waiting && canResume && (
                  <button
                    className="btn"
                    disabled={pending}
                    onClick={() => act(() => api.resume(id))}
                  >
                    Check for updates
                  </button>
                )}
                <TaskLink url={c.task_url} />
              </div>
            </div>
          )}
        </section>
        <div className="stack">
          <section className="panel settings">
            <h2>
              <Film />
              Video settings
            </h2>
            <dl>
              {[
                [Monitor, 'Platform', b.platform],
                [Clock3, 'Duration', b.duration_seconds + ' seconds'],
                [Ratio, 'Aspect ratio', b.aspect_ratio],
                [b.audio_policy === 'no_audio' ? VolumeX : Volume2, 'Audio', audioLabel(b)],
              ].map(([Icon, label, value]) => (
                <div key={String(label)}>
                  <dt>
                    <Icon size={16} />
                    {String(label)}
                  </dt>
                  <dd>{String(value)}</dd>
                </div>
              ))}
            </dl>
          </section>
          <section className="panel brief">
            <h2>
              <FileText />
              Creative brief
            </h2>
            {c.prompt.split('\n').map((line, i) => (
              <p key={i}>{line}</p>
            ))}
          </section>
        </div>
      </div>
      {modal && (
        <Confirmation
          action={modal}
          b={b}
          close={() => show(undefined)}
          confirm={() => {
            show(undefined)
            void act(() => api[modal](id))
          }}
        />
      )}
    </>
  )
}
