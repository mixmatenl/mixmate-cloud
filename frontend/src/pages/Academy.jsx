import React, { useEffect, useState } from 'react'
import { api } from '../api.js'
import Block, { INTERACTIVE } from '../academy/Blocks.jsx'
import Dossier from '../academy/Dossier.jsx'
import '../academy/academy.css'

// Het onboardingsprogramma, in de volgorde waarin een nieuwe medewerker het doorloopt
const PHASES = [
  ['Fase 1 · Je eerste dag', ['welkom', 'schoonmaken']],
  ['Fase 2 · Onze machines', ['mate1', 'mate1-co2', 'mate1-pro', 'mate2', 'mate2-pro']],
  ['Fase 3 · Verkopen', ['verkoopmethodes', 'sales', 'bijverkoop', 'pilot', 'cijfers']],
]
const isDone = (m, pr) => pr.passed && (!m.practical || !!pr.signed_by)

/** Alleen cursussen met een toets tellen mee; cursussen in opbouw nog niet. */
function onboarding(modules, progress) {
  const list = PHASES.flatMap(([, ids]) => ids).map(id => modules.find(m => m.id === id)).filter(m => m?.questions.length)
  const done = list.filter(m => isDone(m, progress[m.id])).length
  return { done, total: list.length, pct: list.length ? Math.round(done / list.length * 100) : 0, next: list.find(m => !isDone(m, progress[m.id])) }
}

const COVER = ['#25645c,#37c2a8', '#1d3f72,#4a90e2', '#3b2667,#8e5bd0', '#7a3d00,#f2a93b', '#6d1f2f,#e2637a', '#1d1d1f,#5a5a66']

/** introductie → (onderdeel → vragen) × n → samenvatting → eindtoets */
function screensFor(m) {
  const s = [{ kind: 'intro', label: 'Introductie' }]
  m.parts.forEach((p, i) => {
    s.push({ kind: 'part', i, label: `Onderdeel ${i + 1}: ${p.title}` })
    if (p.questions.length) s.push({ kind: 'check', i, label: `Vragen onderdeel ${i + 1}` })
  })
  if (m.recap.length) s.push({ kind: 'recap', label: 'Samenvatting' })
  if (m.questions.length) s.push({ kind: 'quiz', label: 'Eindtoets' })
  return s
}

const storage = {
  get(k) { try { return Number(localStorage.getItem(k)) || 0 } catch { return 0 } },
  set(k, v) { try { localStorage.setItem(k, v) } catch { /* privémodus */ } },
}

function Question({ n, q, value, onPick, feedback }) {
  return (
    <div className="ac-box">
      <b>{n}. {q.q}</b>
      {q.options.map((o, j) => (
        <button key={o} type="button" className={`ac-option ${value === j ? (feedback ? (feedback.correct ? 'good' : 'bad') : 'good') : ''}`}
          aria-pressed={value === j} onClick={() => onPick(j)}>{o}</button>
      ))}
      {feedback && <div className={`ac-feedback ac-enter ${feedback.correct ? 'good' : 'bad'}`}>{feedback.correct ? 'Goed. ' : 'Niet goed. '}{feedback.explain}</div>}
    </div>
  )
}

function Course({ module: m, onBack, onDone }) {
  const screens = screensFor(m)
  const key = `academy_pos_${m.id}`
  const [step, setStep] = useState(() => Math.min(storage.get(key), screens.length - 1))
  const [done, setDone] = useState({})       // afgeronde oefeningen "deel-blok"
  const [picked, setPicked] = useState({})   // oefenvragen "deel-vraag"
  const [answers, setAnswers] = useState({})
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const s = screens[step]
  const part = s.i !== undefined ? m.parts[s.i] : null

  useEffect(() => { storage.set(key, step); window.scrollTo(0, 0) }, [step])

  // "Verder" kan pas als de oefeningen gedaan en de vragen goed beantwoord zijn
  const open = s.kind === 'part' ? part.blocks.filter((b, j) => INTERACTIVE.includes(b.t) && !done[`${s.i}-${j}`]).length
    : s.kind === 'check' ? part.questions.filter((q, j) => picked[`${s.i}-${j}`] !== q.answer).length : 0
  const complete = m.questions.every((_, i) => answers[i] !== undefined)

  async function submit() {
    setBusy(true); setError(null)
    try { setResult(await api.academyQuiz(m.id, m.questions.map((_, i) => answers[i]))); storage.set(key, 0); onDone() }
    catch (e) { setError(e.message) } finally { setBusy(false) }
  }

  return (
    <div>
      <div className="ac-nav" style={{ marginBottom: 16 }}>
        <button type="button" className="ac-btn ghost" onClick={onBack}>← Alle cursussen</button>
        <span className="ac-muted">{m.title} · {step + 1} van {screens.length}</span>
      </div>
      <div className="ac-progress">{screens.map((x, i) => <i key={x.label} className={i <= step ? 'on' : ''} />)}</div>

      <div key={step} className="ac-card ac-enter">
        <div className="ac-kicker">{s.label}</div>
        {s.kind === 'intro' && (
          <>
            <h2>{m.title}</h2>
            <p className="ac-text">{m.intro.text}</p>
            <h3 className="ac-h3">Wat ga je leren</h3>
            <ul className="ac-list">{m.intro.goals.map(g => <li key={g}>{g}</li>)}</ul>
            <p className="ac-muted">Ongeveer {m.minutes} minuten · je kunt stoppen en later verdergaan.</p>
          </>
        )}
        {s.kind === 'part' && (
          <>
            <h2>{part.title}</h2>
            {part.blocks.map((b, j) => <Block key={`${s.i}-${j}`} b={b} onDone={() => setDone(d => ({ ...d, [`${s.i}-${j}`]: true }))} />)}
          </>
        )}
        {s.kind === 'check' && (
          <>
            <h2>Even controleren: {part.title}</h2>
            {part.questions.map((q, j) => {
              const v = picked[`${s.i}-${j}`]
              return <Question key={q.q} n={j + 1} q={q} value={v} onPick={x => setPicked(p => ({ ...p, [`${s.i}-${j}`]: x }))}
                feedback={v === undefined ? null : { correct: v === q.answer, explain: v === q.answer ? q.explain : 'Probeer het nog eens.' }} />
            })}
          </>
        )}
        {s.kind === 'recap' && (
          <>
            <h2>Samenvatting</h2>
            <ul className="ac-list">{m.recap.map(x => <li key={x}>{x}</li>)}</ul>
          </>
        )}
        {s.kind === 'quiz' && (
          <>
            <h2>Vragen over alle onderdelen</h2>
            {m.questions.map((q, i) => <Question key={q.q} n={i + 1} q={q} value={answers[i]} feedback={result?.feedback[i]}
              onPick={x => !result && setAnswers(a => ({ ...a, [i]: x }))} />)}
            {result && (
              <div className="ac-box ac-enter" style={{ textAlign: 'center' }}>
                <div className="ac-big">{result.score} van {result.total} goed</div>
                <span>{result.passed ? (m.practical ? 'Geslaagd! Laat nu de praktijk aftekenen.' : 'Geslaagd!') : 'Nog niet gehaald. Kijk de onderdelen terug en probeer het opnieuw.'}</span>
              </div>
            )}
          </>
        )}
      </div>

      {error && <div className="ac-feedback bad" style={{ marginBottom: 12 }}>{error}</div>}
      <div className="ac-nav">
        {step > 0 && !result && <button type="button" className="ac-btn ghost" onClick={() => setStep(step - 1)}>Vorige</button>}
        {s.kind !== 'quiz' && step < screens.length - 1 && <button type="button" className="ac-btn" disabled={open > 0} onClick={() => setStep(step + 1)}>Verder</button>}
        {s.kind !== 'quiz' && step === screens.length - 1 && <button type="button" className="ac-btn" onClick={() => { storage.set(key, 0); onBack() }}>Klaar</button>}
        {s.kind === 'quiz' && !result && <button type="button" className="ac-btn" disabled={!complete || busy} onClick={submit}>Inleveren</button>}
        {result && !result.passed && <button type="button" className="ac-btn" onClick={() => { setResult(null); setAnswers({}); setStep(0) }}>Opnieuw</button>}
        {result?.passed && <button type="button" className="ac-btn" onClick={onBack}>Terug naar de cursussen</button>}
        {open > 0 && <span className="ac-muted">{s.kind === 'part' ? `Nog ${open} oefening${open > 1 ? 'en' : ''} te doen` : 'Beantwoord eerst alle vragen goed'}</span>}
      </div>
    </div>
  )
}

function AddEmployee({ onAdd, busy }) {
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  return (
    <form className="ac-card" onSubmit={async e => { e.preventDefault(); if (await onAdd(name, email)) { setName(''); setEmail('') } }}>
      <h2 style={{ fontSize: 18 }}>Medewerker uitnodigen</h2>
      <div className="ac-nav">
        <input className="ac-input" required placeholder="Naam" value={name} onChange={e => setName(e.target.value)} />
        <input className="ac-input" required type="email" placeholder="E-mailadres" value={email} onChange={e => setEmail(e.target.value)} />
        <button type="submit" className="ac-btn" disabled={busy}>{busy ? 'Bezig…' : 'Uitnodigen'}</button>
      </div>
      <p className="ac-muted" style={{ margin: '10px 0 0' }}>De medewerker krijgt twee mails en kiest zelf een wachtwoord. Een privéadres mag ook.</p>
    </form>
  )
}

function Team({ modules, me, isHr }) {
  const [team, setTeam] = useState(null)
  const [msg, setMsg] = useState(null)
  const [busy, setBusy] = useState(false)
  const [dossier, setDossier] = useState(null)
  const load = () => api.academyTeam().then(setTeam).catch(e => setMsg({ text: e.message }))
  useEffect(() => { load() }, [])

  async function run(fn, ok) {
    setMsg(null); setBusy(true)
    try { await fn(); await load(); if (ok) setMsg({ ok: true, text: ok }); return true }
    catch (e) { setMsg({ text: e.message }); await load(); return false }
    finally { setBusy(false) }
  }

  if (!team) return <div className="ac-muted">{msg?.text || 'Laden…'}</div>
  return (
    <div>
      {msg && <div className={`ac-feedback ${msg.ok ? 'good' : 'bad'}`} style={{ marginBottom: 12 }}>{msg.text}</div>}
      <AddEmployee busy={busy} onAdd={(n, e) => run(() => api.academyAdd(n, e), `Uitnodiging verstuurd naar ${e}`)} />
      {team.map(p => {
        const o = onboarding(modules, p.progress)
        return (
        <div key={p.id} className="ac-card">
          <div className="ac-nav" style={{ justifyContent: 'space-between' }}>
            <div><b>{p.name || p.email}</b><div className="ac-muted">{p.email}{p.invited ? ' · uitnodiging nog niet geaccepteerd' : ''}</div></div>
            <button type="button" className="ac-btn ghost" onClick={() => {
              if (window.confirm(`Welkomstmail en cursusuitnodiging sturen naar ${p.email}?`)) run(() => api.academyInvite(p.id), `Mails verstuurd naar ${p.email}`)
            }}>{p.welcomed_at ? 'Opnieuw mailen' : 'Stuur welkomstmail'}</button>
            {p.id !== me && (
              <button type="button" className="ac-btn ghost" onClick={() => {
                if (window.confirm(`Toegang tot de Academy intrekken voor ${p.email}?`)) run(() => api.academyRemove(p.id), 'Toegang ingetrokken')
              }}>Verwijderen</button>
            )}
          </div>
          {isHr && (
            <button type="button" className="ac-btn ghost" style={{ marginTop: 10 }} onClick={() => setDossier(dossier === p.id ? null : p.id)}>
              {dossier === p.id ? 'Dossier sluiten' : 'Contract en documenten'}
            </button>
          )}
          {isHr && dossier === p.id && <Dossier personId={p.id} personName={p.name || p.email} />}
          <div className="ac-bar"><i style={{ width: `${o.pct}%` }} /></div>
          <div className="ac-muted">Onboarding {o.pct}% · {o.done} van {o.total} cursussen afgerond</div>
          {modules.map(m => {
            const pr = p.progress[m.id]
            return (
              <div key={m.id} className="ac-nav" style={{ justifyContent: 'space-between', padding: '8px 0', borderTop: '1px solid #f2f2f7', marginTop: 8 }}>
                <span style={{ fontSize: 14 }}>{m.title}</span>
                <span className="ac-nav">
                  <span className={`ac-badge ${pr.passed ? 'good' : ''}`}>{pr.passed ? 'Toets gehaald' : pr.score === null ? 'Nog niet gedaan' : `${pr.score}/${pr.total}`}</span>
                  {p.id !== me && m.practical && (
                    <label className="ac-muted" title={m.practical} style={{ cursor: 'pointer' }}>
                      <input type="checkbox" checked={!!pr.signed_by} onChange={e => { const on = e.target.checked; run(() => api.academySignoff(p.id, m.id, on)) }} />{' '}
                      {pr.signed_by ? `Praktijk: ${pr.signed_by}` : 'Praktijk aftekenen'}
                    </label>
                  )}
                </span>
              </div>
            )
          })}
        </div>
        )
      })}
    </div>
  )
}

/** Zodra de Academy een eigen adres heeft, stuurt het portaal daarheen door. */
export function PortalAcademy() {
  const [access, setAccess] = useState(null)
  useEffect(() => { api.academyAccess().then(setAccess).catch(() => setAccess({ url: '' })) }, [])
  useEffect(() => { if (access?.url) window.location.replace(access.url) }, [access])
  if (!access || access.url) return null
  return <Academy />
}

export default function Academy({ standalone, onLogout }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [open, setOpen] = useState(null)
  const [tab, setTab] = useState('mine')

  const load = () => api.academy().then(setData).catch(e => setError(e.message))
  useEffect(() => { load() }, [])

  const course = data?.modules.find(m => m.id === open)
  const testable = data ? data.modules.filter(m => m.questions.length) : []
  const plan = data ? onboarding(data.modules, data.progress) : null

  return (
    <div className={`ac ${standalone ? '' : 'in-portal'}`}>
      {standalone && (
        <div className="ac-nav" style={{ justifyContent: 'space-between', marginBottom: 20 }}>
          <b>MIXMATE <span style={{ color: '#6e6e73' }}>Academy</span></b>
          <button type="button" className="ac-btn ghost" onClick={onLogout}>Uitloggen</button>
        </div>
      )}
      {error && <div className="ac-card">{error}</div>}
      {!data && !error && <div className="ac-muted">Laden…</div>}

      {course && <Course module={course} onBack={() => setOpen(null)} onDone={load} />}

      {data && !course && (
        <>
          <div className="ac-hero ac-enter">
            <div>
              <h1>MIXMATE Academy</h1>
              <p>Welkom bij Team MIXMATE. Dit is je onboardingsprogramma.</p>
              <div className="ac-bar light"><i style={{ width: `${plan.pct}%` }} /></div>
              {plan.next && <button type="button" className="ac-btn light" onClick={() => setOpen(plan.next.id)}>Ga verder: {plan.next.title}</button>}
            </div>
            <div style={{ textAlign: 'center' }}><div className="ac-big">{plan.pct}%</div><p>{plan.done} van {plan.total} afgerond</p></div>
          </div>
          {(
            <div className="ac-nav">
              <button type="button" className={`ac-btn ${tab === 'mine' ? '' : 'ghost'}`} onClick={() => setTab('mine')}>Cursussen</button>
              <button type="button" className={`ac-btn ${tab === 'docs' ? '' : 'ghost'}`} onClick={() => setTab('docs')}>Mijn dossier</button>
              {data.is_manager && <button type="button" className={`ac-btn ${tab === 'team' ? '' : 'ghost'}`} onClick={() => setTab('team')}>Team</button>}
            </div>
          )}
          {tab === 'docs' ? <div style={{ marginTop: 16 }}><Dossier /></div>
            : tab === 'team' ? <div style={{ marginTop: 16 }}><Team modules={testable} me={data.me} isHr={data.is_hr} /></div> : PHASES.map(([title, ids]) => (
            <div key={title}>
              <div className="ac-section">{title}</div>
              <div className="ac-grid">
                {ids.map((id, n) => {
                  const m = data.modules.find(x => x.id === id)
                  if (!m) return null
                  const pr = data.progress[id]
                  return (
                    <button key={id} type="button" className="ac-course ac-enter" style={{ animationDelay: `${n * .05}s` }} onClick={() => setOpen(id)}>
                      <span className="ac-cover" style={{ background: `linear-gradient(135deg,${COVER[n % COVER.length]})` }}>{m.title}</span>
                      <span className="ac-body">
                        <small>{m.summary}</small>
                        <small>{m.parts.length} onderdelen · ca. {m.minutes} min</small>
                        <span className={`ac-badge ${pr.passed ? 'good' : ''}`}>{!m.questions.length ? 'In opbouw' : pr.passed ? '✓ Gehaald' : 'Te doen'}</span>
                        {pr.signed_by && <span className="ac-badge good">✓ Praktijk: {pr.signed_by}</span>}
                      </span>
                    </button>
                  )
                })}
              </div>
            </div>
          ))}
        </>
      )}
    </div>
  )
}
