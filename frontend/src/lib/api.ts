import type { Brief, Campaign, Status, Result, Answer, Interaction } from '../types/campaign'

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly result?: Result,
  ) {
    super(message)
  }
}

async function request<T>(
  path: string,
  signal?: AbortSignal,
  post?: { body?: unknown },
): Promise<T> {
  let response: Response
  try {
    response = await fetch('/api/' + path, {
      cache: 'no-store',
      signal,
      method: post ? 'POST' : 'GET',
      ...(post?.body
        ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(post.body) }
        : {}),
    })
  } catch {
    throw new ApiError('Cannot reach the local backend. Check that FastAPI is running.', 0)
  }
  const data = await response.json().catch(() => null)
  if (!response.ok || !data) {
    let message = 'The backend is unavailable. Check FastAPI and try again.'
    if (typeof data?.detail === 'string') message = data.detail
    else if (Array.isArray(data?.detail))
      message = data.detail
        .map((d: { loc: string[]; msg: string }) =>
          [d.loc.at(-1)?.toString().replaceAll('_', ' '), d.msg].join(' — '),
        )
        .join('. ')
    throw new ApiError(message, response.status, data?.result_id ? data : undefined)
  }
  return data
}
const path = (id: string) => 'campaigns/' + encodeURIComponent(id)
export const api = {
  health: (s: AbortSignal) => request<{ status: string }>('health', s),
  list: (s: AbortSignal) => request<Campaign[]>('campaigns', s),
  create: (body: Brief) => request<Campaign>('campaigns', undefined, { body }),
  get: (id: string, s: AbortSignal) => request<Campaign>(path(id), s),
  status: (id: string, s: AbortSignal) => request<Status>(path(id) + '/status', s),
  result: (id: string, s: AbortSignal) => request<Result>(path(id) + '/result', s),
  generate: (id: string) =>
    request<Status>(path(id) + '/generate', undefined, { body: { confirm_generation: true } }),
  cancel: (id: string) =>
    request<Status>(path(id) + '/cancel', undefined, { body: { confirm_cancellation: true } }),
  resume: (id: string) => request<Status>(path(id) + '/resume', undefined, {}),
  respond: (id: string, q: Interaction, answer: Answer) =>
    request<Status>(path(id) + '/respond', undefined, {
      body: {
        interaction_id: q.interaction_id,
        revision: q.revision,
        answer,
      },
    }),
}
