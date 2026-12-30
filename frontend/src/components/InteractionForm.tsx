import { useState, type FormEvent } from 'react'
import { MessageSquareText } from 'lucide-react'
import type { Answer, Interaction } from '../types/campaign'
import { Problem } from './Common'

interface Field {
  type?: string
  title?: string
  description?: string
  enum?: string[]
  minLength?: number
  maxLength?: number
  minimum?: number
  maximum?: number
}
function simple(schema: Answer) {
  if (
    !schema.properties ||
    typeof schema.properties !== 'object' ||
    schema.oneOf ||
    schema.anyOf ||
    schema.allOf ||
    schema.if ||
    schema.$ref ||
    schema.not ||
    schema.dependentSchemas
  )
    return
  const fields = Object.entries(schema.properties) as [string, Field][]
  if (
    fields.length &&
    fields.every(
      ([, f]) =>
        f &&
        (!f.enum || (Array.isArray(f.enum) && f.enum.every((s) => typeof s === 'string'))) &&
        (f.enum || ['string', 'boolean', 'integer', 'number'].includes(f.type || '')),
    )
  )
    return fields
}

export default function InteractionForm({
  q,
  send,
  busy,
}: {
  q: Interaction
  send: (a: Answer) => void
  busy: boolean
}) {
  const [error, fail] = useState('')
  const schema = q.response_schema
  const nativeEditor = schema.not === true || JSON.stringify(schema.not) === '{}'
  const fields = simple(schema)
  const required = Array.isArray(schema.required) ? schema.required : []
  const decisions = fields?.find(([key]) => key === 'decision')?.[1].enum
  const plan = q.kind === 'plan_review'
  const structured = !fields || (plan && !decisions?.some((d) => d === 'approve' || d === 'cancel'))
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const button = (e.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null
    const data = new FormData(e.currentTarget)
    let answer: Answer
    if (structured) {
      try {
        answer = JSON.parse(String(data.get('json')))
        if (!answer || Array.isArray(answer) || typeof answer !== 'object') throw Error()
      } catch {
        return fail('Enter a valid JSON object.')
      }
    } else {
      answer = Object.fromEntries(
        fields.flatMap(([name, f]) => {
          const value = data.get(name)
          if (value === null || value === '') return []
          return [
            [
              name,
              f.type === 'boolean'
                ? value === 'true'
                : ['integer', 'number'].includes(f.type || '')
                  ? Number(value)
                  : value,
            ],
          ]
        }),
      )
      if (plan) answer.decision = button?.value
    }
    if (plan && answer.decision !== 'approve' && answer.decision !== 'cancel')
      return fail('Choose an explicit plan decision.')
    fail('')
    send(answer)
  }
  if (nativeEditor)
    return (
      <div className="space-y-3">
        <h2>Input needed</h2>
        <p>{q.prompt}</p>
        <p className="muted">
          Complete this step in the Ludyte Task editor, then check for updates.
        </p>
      </div>
    )
  return (
    <form onSubmit={submit} className="panel question" autoComplete="off">
      <h2>
        <MessageSquareText />
        {plan ? 'Review plan' : 'Input needed'}
      </h2>
      <p className="whitespace-pre-wrap">{q.prompt}</p>
      {[q.context, ...q.pending_questions].map(
        (context, i) =>
          Object.keys(context).length > 0 && <pre key={i}>{JSON.stringify(context, null, 2)}</pre>,
      )}
      {structured ? (
        <>
          <details open>
            <summary>Response schema</summary>
            <pre>{JSON.stringify(schema, null, 2)}</pre>
          </details>
          <label className="field">
            Response (JSON object)
            <textarea rows={5} name="json" required spellCheck={false} />
          </label>
        </>
      ) : (
        fields.map(([key, f]) =>
          plan && key === 'decision' ? null : (
            <label className="field" key={key}>
              {f.title || key.replaceAll('_', ' ')}
              {f.description && <span className="note">{f.description}</span>}
              {f.enum || f.type === 'boolean' ? (
                <select name={key} required={required.includes(key)} defaultValue="">
                  <option value="">Choose an answer…</option>
                  {(f.enum || ['true', 'false']).map((v) => (
                    <option key={v} value={v}>
                      {v}
                    </option>
                  ))}
                </select>
              ) : f.type === 'string' ? (
                <textarea
                  name={key}
                  required={required.includes(key)}
                  minLength={f.minLength}
                  maxLength={f.maxLength}
                />
              ) : (
                <input
                  name={key}
                  required={required.includes(key)}
                  type="number"
                  min={f.minimum}
                  max={f.maximum}
                  step={f.type === 'integer' ? 1 : 'any'}
                />
              )}
            </label>
          ),
        )
      )}
      {error && <Problem message={error} />}
      {plan && !structured ? (
        <div className="flex flex-wrap gap-2">
          {/* Prevent Enter in an auxiliary text field from choosing a plan decision. */}
          <button type="submit" disabled hidden />
          {decisions?.includes('cancel') && (
            <button className="btn" value="cancel" disabled={busy}>
              Reject plan
            </button>
          )}
          {decisions?.includes('approve') && (
            <button className="btn primary" value="approve" disabled={busy}>
              Approve plan
            </button>
          )}
        </div>
      ) : (
        <button className="btn primary" disabled={busy}>
          Send response
        </button>
      )}
    </form>
  )
}
