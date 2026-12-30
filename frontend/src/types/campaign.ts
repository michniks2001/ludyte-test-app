export interface Brief {
  campaign_name: string
  brand_name: string
  product_description: string
  target_audience: string
  platform: string
  objective: string
  tone: string
  visual_style: string
  duration_seconds: number
  aspect_ratio: string
  call_to_action: string
  audio_policy: 'prompt_only' | 'no_audio'
  audio_instructions?: string | null
  additional_instructions?: string | null
}
export type Answer = Record<string, unknown>
export interface Interaction {
  interaction_id: string
  revision: number
  kind: 'question' | 'plan_review' | 'input_request'
  prompt: string
  response_schema: Answer
  pending_questions: Answer[]
  context: Answer
}
export const labels = {
  draft: 'Draft',
  queued: 'Queued',
  planning: 'Planning',
  awaiting_input: 'Needs input',
  generating: 'Generating',
  completed: 'Completed',
  failed: 'Failed',
  cancelled: 'Cancelled',
}
export const interruptions = {
  uncertain: 'Submission uncertain',
  timed_out: 'Monitoring timed out',
  disconnected: 'Monitoring paused',
}
export interface Status {
  campaign_id: string
  status: keyof typeof labels
  monitoring:
    | 'idle'
    | 'starting'
    | 'submitting'
    | 'monitoring'
    | 'responding'
    | 'cancelling'
    | keyof typeof interruptions
  updated_at: string
  session_id: string | null
  task_run_id: string | null
  current_run_id: string | null
  child_run_ids: string[]
  progress_percent: number | null
  estimated_wait_seconds: number | null
  pending_interaction: Interaction | null
  error: { code: string; message: string } | null
  task_url: string | null
}
export interface Campaign extends Status {
  brief: Brief
  prompt: string
  created_at: string
}
export interface Result {
  campaign_id: string
  session_id: string
  task_run_id: string
  run_id: string
  result_id: string
  asset_id: string | null
  content_type: string | null
  download_url: string | null
  url_expires_at: string | null
  task_url: string | null
}
export function interrupted(c: Status) {
  return c.monitoring in interruptions
}
export function active(c: Status) {
  return (
    !interrupted(c) &&
    (['queued', 'planning', 'generating'].includes(c.status) ||
      ['responding', 'cancelling'].includes(c.monitoring))
  )
}
export function stateLabel(c: Status) {
  if (c.monitoring in interruptions)
    return interruptions[c.monitoring as keyof typeof interruptions]
  if (c.monitoring === 'cancelling') return 'Cancellation requested'
  if (c.monitoring === 'responding') return 'Sending response'
  return labels[c.status]
}
