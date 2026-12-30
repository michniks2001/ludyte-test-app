import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import App from './App'
import type { Campaign, Interaction } from './types/campaign'

const base = '/api/campaigns'
const draft: Campaign = {
  campaign_id: 'one',
  status: 'draft',
  monitoring: 'idle',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  error: null,
  task_url: null,
  session_id: null,
  task_run_id: null,
  current_run_id: null,
  child_run_ids: [],
  progress_percent: null,
  estimated_wait_seconds: null,
  pending_interaction: null,
  prompt: 'A sample creative brief.',
  brief: {
    campaign_name: 'Winter',
    brand_name: 'Nook',
    product_description: 'Coffee',
    target_audience: 'Students',
    platform: 'Instagram Reels',
    objective: 'Sales',
    tone: 'Warm',
    visual_style: 'Film',
    call_to_action: 'Visit us',
    duration_seconds: 10,
    aspect_ratio: '9:16',
    audio_policy: 'prompt_only',
  },
}
const running: Campaign = {
  ...draft,
  status: 'generating',
  monitoring: 'monitoring',
  session_id: 's',
  task_run_id: 'task',
  current_run_id: 'child',
}
const completed: Campaign = { ...running, status: 'completed', monitoring: 'idle' }
const result = {
  campaign_id: 'one',
  run_id: 'child',
  result_id: 'r',
  asset_id: 'a',
  content_type: 'video/mp4',
  download_url: 'https://media.example/video.mp4',
}
const review: Interaction = {
  kind: 'plan_review',
  interaction_id: 'plan',
  revision: 4,
  prompt: 'Can we proceed?',
  context: { plan: 'Show the cafe' },
  pending_questions: [],
  response_schema: {
    type: 'object',
    properties: { decision: { enum: ['approve', 'cancel'] } },
    required: ['decision'],
  },
}
const waiting: Campaign = {
  ...running,
  status: 'awaiting_input',
  monitoring: 'idle',
  pending_interaction: review,
}
function json(data: unknown, status = 200) {
  return Response.json(data, { status })
}
type Handler = (path: string, init: RequestInit) => Response | Promise<Response>
function visit(c: Campaign, handler?: Handler, path = '/campaigns/one') {
  const writes = vi.fn()
  const fetcher = vi.fn(async (url: string, init: RequestInit) => {
    if (url === '/api/health') return json({ status: 'ok' })
    if (init.method === 'POST') writes(url, init.body ? JSON.parse(String(init.body)) : null)
    if (url === base + '/one') return json(c)
    if (handler) return handler(url, init)
    throw Error('Unexpected request')
  })
  vi.stubGlobal('fetch', fetcher)
  const view = render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  )
  return { writes, fetcher, ...view }
}
it('validates trimmed fields and only creates a silent draft', async () => {
  const user = userEvent.setup()
  const { writes } = visit(draft, () => json(draft, 201), '/campaigns/new')
  expect(screen.getByLabelText('Generate with audio')).toBeChecked()
  expect(screen.getByLabelText(/Audio instructions/)).toBeVisible()
  await user.click(screen.getByLabelText('Silent video'))
  expect(screen.queryByLabelText(/Audio instructions/)).toBeNull()
  const save = screen.getByText('Save draft')
  await user.type(screen.getByLabelText('Campaign name'), '   ')
  await user.click(save)
  expect(screen.getByLabelText(/Campaign name/)).toHaveFocus()
  expect(writes).not.toHaveBeenCalled()
  for (const [name, value] of Object.entries(draft.brief)) {
    const input = document.querySelector(
      'input[name="' + name + '"]:not([type=radio]),textarea[name="' + name + '"]',
    )
    if (input) fireEvent.change(input, { target: { value } })
  }
  await user.click(save)
  expect(await screen.findByText(draft.prompt)).toBeVisible()
  expect(writes).toHaveBeenCalledExactlyOnceWith(base, {
    ...draft.brief,
    audio_policy: 'no_audio',
    audio_instructions: null,
    additional_instructions: null,
  })
})
it('searches by brand, filters status and requests only one featured result', async () => {
  const { fetcher } = visit(
    draft,
    (url) =>
      url === base
        ? json([
            draft,
            completed,
            { ...completed, campaign_id: 'two', brief: { ...draft.brief, brand_name: 'Peak' } },
          ])
        : json(result),
    '/',
  )
  await screen.findByText('Peak')
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'peak' } })
  expect(screen.getByText('Peak')).toBeVisible()
  fireEvent.change(screen.getByLabelText('Filter by status'), { target: { value: 'draft' } })
  expect(screen.getByText('No matching campaigns')).toBeVisible()
  expect(fetcher.mock.calls.filter(([u]) => u.endsWith('/result'))).toHaveLength(1)
})
it('requires explicit generation confirmation and prevents duplicate starts', async () => {
  const user = userEvent.setup()
  const { writes } = visit(draft, () => json(running, 202))
  await user.click(await screen.findByText('Generate video'))
  expect(screen.getByRole('dialog')).toHaveTextContent('Ludyte credits')
  await user.click(screen.getByText('Go back'))
  expect(writes).not.toHaveBeenCalled()
  await user.click(screen.getByText('Generate video'))
  await user.click(screen.getByText('Confirm generation'))
  expect(await screen.findByRole('progressbar')).not.toHaveAttribute('value')
  expect(screen.queryByText('Generate video')).toBeNull()
  expect(writes).toHaveBeenCalledExactlyOnceWith(base + '/one/generate', {
    confirm_generation: true,
  })
})
it('polls cached status serially, recovers from a read failure and stops at completion', async () => {
  vi.useFakeTimers()
  let finish!: (r: Response) => void
  const blocked = new Promise<Response>((r) => {
    finish = r
  })
  const reads = vi
    .fn()
    .mockReturnValueOnce(blocked)
    .mockRejectedValueOnce(Error())
    .mockResolvedValueOnce(json(completed))
  const { writes } = visit(
    { ...running, progress_percent: 43, estimated_wait_seconds: 99 },
    (url) => (url.endsWith('/status') ? reads() : json(result)),
  )
  const tick = (ms: number) =>
    act(async () => {
      await vi.advanceTimersByTimeAsync(ms)
    })
  await tick(0)
  expect(screen.getByText('43%')).toBeVisible()
  expect(screen.getByText(/99s/)).toBeVisible()
  await tick(14000)
  expect(reads).toHaveBeenCalledTimes(1)
  finish(json(running))
  await tick(0)
  await tick(4000)
  expect(screen.getByRole('alert')).toHaveTextContent('Cannot reach')
  await tick(12000)
  expect(reads).toHaveBeenCalledTimes(3)
  expect(screen.getByText('Completed', { selector: 'span' })).toBeVisible()
  expect(writes).not.toHaveBeenCalled()
})
it('cancels only after confirmation and waits for a provider state', async () => {
  const { writes } = visit(running, () => json({ ...running, monitoring: 'cancelling' }))
  fireEvent.click(await screen.findByText('Cancel generation'))
  expect(writes).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('Confirm cancellation'))
  await screen.findAllByText('Cancellation requested')
  expect(screen.queryByText('Cancelled')).toBeNull()
  expect(writes).toHaveBeenCalledExactlyOnceWith(base + '/one/cancel', {
    confirm_cancellation: true,
  })
})
it.each(['disconnected', 'timed_out', 'uncertain'] as const)(
  'checks an existing %s run only upon request',
  async (monitoring) => {
    const { writes } = visit({ ...running, monitoring }, () => json(running))
    const resume = await screen.findByText('Resume monitoring')
    expect(writes).not.toHaveBeenCalled()
    expect(screen.queryByText('Failed')).toBeNull()
    fireEvent.click(resume)
    await screen.findByRole('progressbar')
    expect(writes).toHaveBeenCalledExactlyOnceWith(base + '/one/resume', null)
  },
)
it('blocks another start and unsafe recovery for an uncertain write', async () => {
  const { writes } = visit({
    ...running,
    monitoring: 'uncertain',
    task_run_id: null,
    error: { code: 'uncertain', message: 'Inspect Task.' },
  })
  expect(await screen.findByText('Inspect Task.')).toBeVisible()
  expect(screen.queryByText(/Resume monitoring|Generate video/)).toBeNull()
  expect(writes).not.toHaveBeenCalled()
})
it.each([
  ['Approve plan', 'approve'],
  ['Reject plan', 'cancel'],
])('sends a deliberate plan response for %s', async (label, decision) => {
  const { writes } = visit(waiting, () => json(running))
  expect(await screen.findByText(/Show the cafe/)).toBeVisible()
  expect(writes).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText(label))
  await screen.findByRole('progressbar')
  expect(writes).toHaveBeenCalledExactlyOnceWith(base + '/one/respond', {
    interaction_id: 'plan',
    revision: 4,
    answer: { decision },
  })
})
it('renders a question from schema and displays a conflict', async () => {
  const { writes } = visit(
    {
      ...waiting,
      pending_interaction: {
        ...review,
        kind: 'question',
        response_schema: { properties: { tone: { type: 'string' } }, required: ['tone'] },
      },
    },
    () => json({ detail: 'Interaction changed.' }, 409),
  )
  fireEvent.change(await screen.findByLabelText('tone'), { target: { value: 'Quiet' } })
  fireEvent.click(screen.getByText('Send response'))
  expect(await screen.findByRole('alert')).toHaveTextContent('Interaction changed.')
  expect(writes).toHaveBeenCalledExactlyOnceWith(base + '/one/respond', {
    interaction_id: 'plan',
    revision: 4,
    answer: { tone: 'Quiet' },
  })
})
it('accepts only an object in the structured fallback', async () => {
  const { writes } = visit(
    {
      ...waiting,
      pending_interaction: { ...review, kind: 'input_request', response_schema: { oneOf: [] } },
    },
    () => json(running),
  )
  const field = await screen.findByLabelText(/JSON object/)
  fireEvent.change(field, { target: { value: '[]' } })
  fireEvent.click(screen.getByText('Send response'))
  expect(writes).not.toHaveBeenCalled()
  fireEvent.change(field, { target: { value: '{"items":[1]}' } })
  fireEvent.click(screen.getByText('Send response'))
  await screen.findByRole('progressbar')
  expect(writes).toHaveBeenCalledExactlyOnceWith(base + '/one/respond', {
    interaction_id: 'plan',
    revision: 4,
    answer: { items: [1] },
  })
})
it('loads an authorized result without autoplay or local storage', async () => {
  visit(completed, () => json(result))
  expect(await screen.findByText('Open video')).toHaveAttribute('href', result.download_url)
  expect(document.querySelector('video')).not.toHaveAttribute('autoplay')
  expect(localStorage.length).toBe(0)
})
it('keeps metadata when refresh fails and can get a fresh link', async () => {
  let calls = 0
  visit(completed, () =>
    ++calls === 1
      ? json({ ...result, detail: 'Unavailable', download_url: null }, 503)
      : json(result),
  )
  await screen.findByText('Unavailable')
  fireEvent.click(screen.getByText('Video details'))
  expect(screen.getByText('Asset a')).toBeVisible()
  fireEvent.click(screen.getByText('Refresh link'))
  await waitFor(() => expect(screen.getByText('Open video')).toBeVisible())
})

it('directs editor-only requests to the existing Task', async () => {
  const { writes } = visit({
    ...waiting,
    task_url: 'https://ludyte.com/tasks/original',
    pending_interaction: { ...review, kind: 'input_request', response_schema: { not: {} } },
  })
  expect(await screen.findByText(/Task editor/)).toBeVisible()
  expect(screen.getByText('Ludyte Task')).toHaveAttribute(
    'href',
    'https://ludyte.com/tasks/original',
  )
  expect(screen.queryByText('Send response')).toBeNull()
  expect(writes).not.toHaveBeenCalled()
})
it('does not use expired result links', async () => {
  visit(completed, () => json({ ...result, url_expires_at: '2020-01-01T00:00:00Z' }))
  await screen.findByText('Refresh link')
  expect(document.querySelector('video')).toBeNull()
  expect(screen.queryByText('Open video')).toBeNull()
})
it('aborts an outstanding status read on unmount', async () => {
  vi.useFakeTimers()
  let signal: AbortSignal | null | undefined
  const { unmount } = visit(running, (_, init) => {
    signal = init.signal
    return new Promise(() => {})
  })
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0)
  })
  await act(async () => {
    await vi.advanceTimersByTimeAsync(4000)
  })
  expect(signal?.aborted).toBe(false)
  unmount()
  expect(signal?.aborted).toBe(true)
})
