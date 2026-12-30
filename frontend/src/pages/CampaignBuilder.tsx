import { useEffect, useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { Clapperboard, FileText, Save, SlidersHorizontal, Volume2, VolumeX } from 'lucide-react'
import { Crumb, Problem, ratioStyle, Spinner } from '../components/Common'
import { api } from '../lib/api'
import type { Brief } from '../types/campaign'

const ratios = ['9:16', '16:9', '1:1', '3:4', '4:3', '21:9']
const durations = [5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 30]
const fields = {
  campaign_name: ['Campaign name', 'Spring launch…'],
  brand_name: ['Brand name', 'Northline…'],
  product_description: ['Product or service', 'Key features and benefits…'],
  target_audience: ['Target audience', 'Independent creators in New York…'],
  objective: ['Campaign objective', 'Increase event registrations…'],
  visual_style: ['Visual style', 'Cinematic, warm lighting…'],
  tone: ['Tone', 'Energetic and inviting…'],
  call_to_action: ['Call to action', 'Reserve your spot…'],
  additional_instructions: ['Creative instructions', 'Scenes, pacing or details to include…'],
  audio_instructions: ['Audio instructions', 'Voiceover, sound effects or original music…'],
  platform: ['Advertising platform', 'Instagram Reels…'],
}
type Name = keyof typeof fields
export default function CampaignBuilder() {
  const [audio, setAudio] = useState<Brief['audio_policy']>('prompt_only')
  const [saving, save] = useState(false)
  const [dirty, edit] = useState(false)
  const [errors, setErrors] = useState<Partial<Record<Name, string>>>({})
  const [error, fail] = useState('')
  const navigate = useNavigate()
  useEffect(() => {
    function warn(e: BeforeUnloadEvent) {
      e.preventDefault()
      e.returnValue = true
    }
    if (dirty) window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])
  function input(name: Name, area = false) {
    const [label, placeholder] = fields[name]
    const optional = name.endsWith('instructions')
    const maxLength = ['campaign_name', 'brand_name', 'platform', 'tone', 'visual_style'].includes(
      name,
    )
      ? 200
      : 2000
    const attrs = {
      name,
      placeholder,
      maxLength,
      required: !optional,
      'aria-invalid': !!errors[name],
      'aria-describedby': errors[name] ? name + '-error' : undefined,
    }
    return (
      <label className="field">
        <span>
          {label}
          {optional && <em>Optional</em>}
        </span>
        {area ? (
          <textarea {...attrs} rows={3} />
        ) : (
          <input
            {...attrs}
            defaultValue={name === 'platform' ? 'Instagram Reels' : ''}
            list={name === 'platform' ? 'platforms' : undefined}
          />
        )}
        {errors[name] && (
          <small id={name + '-error'} role="alert">
            {errors[name]}
          </small>
        )}
      </label>
    )
  }
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (saving) return
    const form = e.currentTarget
    const data = new FormData(form)
    const invalid: typeof errors = {}
    const text = {} as Record<Name, string>
    for (const key of Object.keys(fields) as Name[]) {
      const field = form.elements.namedItem(key) as HTMLInputElement | null
      text[key] = String(data.get(key) ?? '').trim()
      if (field?.required && !text[key])
        invalid[key] = 'Enter ' + fields[key][0].toLowerCase() + '.'
      else if (field && text[key].length > field.maxLength)
        invalid[key] = 'Use up to ' + field.maxLength + ' characters.'
    }
    setErrors(invalid)
    const first = Object.keys(invalid)[0]
    if (first) {
      ;(form.elements.namedItem(first) as HTMLElement).focus()
      return
    }
    save(true)
    fail('')
    try {
      const campaign = await api.create({
        ...text,
        audio_policy: audio,
        audio_instructions: audio === 'prompt_only' ? text.audio_instructions || null : null,
        additional_instructions: text.additional_instructions || null,
        duration_seconds: Number(data.get('duration_seconds')),
        aspect_ratio: String(data.get('aspect_ratio')),
      })
      navigate('/campaigns/' + campaign.campaign_id, { replace: true })
    } catch (e) {
      fail((e as Error).message)
      save(false)
    }
  }
  return (
    <form
      autoComplete="off"
      noValidate
      onSubmit={submit}
      onChange={(event) => {
        edit(true)
        const key = event.target.getAttribute('name') as Name
        if (errors[key]) setErrors({ ...errors, [key]: undefined })
      }}
    >
      <Crumb name="New campaign" />
      <header className="page-title">
        <h1>New campaign</h1>
      </header>
      <div className="builder">
        <div className="stack">
          <section className="panel">
            <h2>
              <FileText /> Campaign information
            </h2>
            <div className="pair">
              {input('campaign_name')}
              {input('brand_name')}
            </div>
            {input('product_description', true)}
            {input('target_audience')}
            {input('objective')}
          </section>
          <section className="panel">
            <h2>
              <Clapperboard />
              Creative direction
            </h2>
            <div className="pair">
              {input('visual_style')}
              {input('tone')}
            </div>
            {input('call_to_action')}
            {input('additional_instructions', true)}
          </section>
        </div>
        <div className="stack">
          <section className="panel">
            <h2>
              <SlidersHorizontal />
              Delivery settings
            </h2>
            {input('platform')}
            <datalist id="platforms">
              {['Instagram Reels', 'TikTok', 'YouTube Shorts', 'YouTube', 'Facebook'].map((p) => (
                <option key={p}>{p}</option>
              ))}
            </datalist>
            <label className="field">
              Video duration
              <select name="duration_seconds" defaultValue="10">
                {durations.map((d) => (
                  <option value={d} key={d}>
                    {d} seconds
                  </option>
                ))}
              </select>
            </label>
            <fieldset>
              <legend>Aspect ratio</legend>
              <div className="ratios">
                {ratios.map((r) => (
                  <label key={r} className="option">
                    <input
                      type="radio"
                      name="aspect_ratio"
                      value={r}
                      defaultChecked={r === '9:16'}
                    />
                    <span className="center h-6">
                      <i style={ratioStyle(r, 22)} />
                    </span>
                    {r}
                  </label>
                ))}
              </div>
            </fieldset>
            <p className="note">
              Ludyte checks available formats and durations for your account when generation starts.
            </p>
          </section>
          <section className="panel">
            <h2>
              <Volume2 />
              Audio
            </h2>
            <fieldset className="audio">
              <legend className="sr-only">Sound</legend>
              {(['prompt_only', 'no_audio'] as const).map((v) => (
                <label className="option" key={v}>
                  <input
                    type="radio"
                    name="audio_policy"
                    checked={audio === v}
                    value={v}
                    onChange={() => setAudio(v)}
                  />
                  {v === 'no_audio' ? (
                    <>
                      <VolumeX />
                      Silent video
                    </>
                  ) : (
                    <>
                      <Volume2 />
                      Generate with audio
                    </>
                  )}
                </label>
              ))}
            </fieldset>
            {audio === 'prompt_only' && input('audio_instructions', true)}
          </section>
          {error && <Problem message={error} />}
          <button className="btn primary save" disabled={saving}>
            {saving ? <Spinner /> : <Save size={17} />}
            {saving ? 'Saving…' : 'Save draft'}
          </button>
          <p className="note text-center">Review your brief before generating a video.</p>
        </div>
      </div>
    </form>
  )
}
