import React, { useEffect, useState } from 'react'
import { api } from '../api.js'

const card = { background: '#fff', borderRadius: 16, padding: 20, boxShadow: '0 1px 3px rgba(0,0,0,.05)', marginBottom: 16 }
const btn = (primary) => ({ border: primary ? 'none' : '1px solid #e5e5ea', background: primary ? '#1d1d1f' : '#fff', color: primary ? '#fff' : '#1d1d1f', borderRadius: 10, padding: '10px 16px', fontSize: 14, fontWeight: 600, cursor: 'pointer', fontFamily: 'inherit' })
const muted = { fontSize: 13, color: '#6e6e73' }

function Badge({ ok, children }) {
  return <span style={{ fontSize: 12, fontWeight: 600, borderRadius: 20, padding: '3px 10px', whiteSpace: 'nowrap', background: ok ? '#e3f6e8' : '#f2f2f7', color: ok ? '#1e7a34' : '#6e6e73' }}>{children}</span>
}

function Module({ module: m, progress, onBack, onDone }) {
  const [step, setStep] = useState(0)          // 0..lessen-1 = les, daarna de quiz
  const [answers, setAnswers] = useState({})
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const hasQuiz = m.questions.length > 0
  const quiz = hasQuiz && step >= m.lessons.length
  const complete = m.questions.every((_, i) => answers[i] !== undefined)

  useEffect(() => { window.scrollTo(0, 0) }, [step])

  async function submit() {
    setBusy(true); setError(null)
    try {
      setResult(await api.academyQuiz(m.id, m.questions.map((_, i) => answers[i])))
      onDone()
    } catch (e) { setError(e.message) } finally { setBusy(false) }
  }

  return (
    <div>
      <button style={{ ...btn(false), marginBottom: 16 }} onClick={onBack}>← Alle modules</button>
      <h1 style={{ fontSize: 24, fontWeight: 700, margin: '0 0 4px' }}>{m.title}</h1>
      <div style={{ ...muted, marginBottom: 12 }}>{quiz ? 'Quiz' : `Les ${step + 1} van ${m.lessons.length}`}</div>
      <div style={{ height: 6, background: '#e5e5ea', borderRadius: 3, marginBottom: 20 }}>
        <div style={{ height: '100%', borderRadius: 3, background: '#1d1d1f', width: `${((step + 1) / (m.lessons.length + (hasQuiz ? 1 : 0))) * 100}%` }} />
      </div>

      {!quiz && (
        <div style={card}>
          <h2 style={{ fontSize: 18, fontWeight: 700, margin: '0 0 12px' }}>{m.lessons[step].title}</h2>
          <ul style={{ margin: 0, paddingLeft: 20, lineHeight: 1.6 }}>
            {m.lessons[step].points.map(p => (
              <li key={p} style={{ listStyle: 'disc', marginBottom: 8, color: p.startsWith('NOG IN TE VULLEN') ? '#b26a00' : '#1d1d1f' }}>{p}</li>
            ))}
          </ul>
        </div>
      )}

      {quiz && m.questions.map((q, i) => (
        <fieldset key={q.q} style={{ ...card, border: 'none', margin: '0 0 16px' }}>
          <legend style={{ float: 'left', width: '100%', fontWeight: 600, marginBottom: 10 }}>{i + 1}. {q.q}</legend>
          <div style={{ clear: 'both' }}>
            {q.options.map((o, j) => (
              <label key={o} style={{ display: 'flex', gap: 10, padding: '8px 0', fontSize: 14, cursor: 'pointer' }}>
                <input type="radio" name={`${m.id}-${i}`} checked={answers[i] === j} disabled={!!result}
                  onChange={() => setAnswers(a => ({ ...a, [i]: j }))} />
                {o}
              </label>
            ))}
          </div>
          {result && (
            <div style={{ fontSize: 13, marginTop: 8, color: result.feedback[i].correct ? '#1e7a34' : '#c22' }}>
              {result.feedback[i].correct ? 'Goed. ' : 'Niet goed. '}{result.feedback[i].explain}
            </div>
          )}
        </fieldset>
      ))}

      {result && (
        <div style={{ ...card, textAlign: 'center' }}>
          <div style={{ fontSize: 18, fontWeight: 700 }}>{result.score} van {result.total} goed</div>
          <div style={{ ...muted, margin: '6px 0 12px' }}>
            {result.passed ? (m.practical ? 'Geslaagd. Vraag nu een collega om de praktijk af te tekenen.' : 'Geslaagd.') : 'Nog niet gehaald. Lees de lessen nog eens door en probeer opnieuw.'}
          </div>
          {result.passed
            ? <button style={btn(true)} onClick={onBack}>Terug naar de modules</button>
            : <button style={btn(true)} onClick={() => { setResult(null); setAnswers({}); setStep(0) }}>Opnieuw</button>}
        </div>
      )}

      {error && <div style={{ color: '#c22', fontSize: 13, marginBottom: 12 }}>{error}</div>}

      {!result && (
        <div style={{ display: 'flex', gap: 8 }}>
          {step > 0 && <button style={btn(false)} onClick={() => setStep(step - 1)}>Vorige</button>}
          {!quiz && (!hasQuiz && step === m.lessons.length - 1
            ? <button style={btn(true)} onClick={onBack}>Klaar</button>
            : <button style={btn(true)} onClick={() => setStep(step + 1)}>{step === m.lessons.length - 1 ? 'Naar de quiz' : 'Volgende'}</button>)}
          {quiz && <button style={{ ...btn(true), opacity: complete && !busy ? 1 : .4 }} disabled={!complete || busy} onClick={submit}>Inleveren</button>}
        </div>
      )}
    </div>
  )
}

function Team({ modules, me }) {
  const [team, setTeam] = useState(null)
  const [error, setError] = useState(null)
  const load = () => api.academyTeam().then(setTeam).catch(e => setError(e.message))
  useEffect(() => { load() }, [])

  async function toggle(person, m, signed) {
    setError(null)
    try { await api.academySignoff(person.id, m.id, signed); await load() }
    catch (e) { setError(e.message) }
  }

  if (!team) return <div style={muted}>{error || 'Laden…'}</div>
  return (
    <div>
      {error && <div style={{ color: '#c22', fontSize: 13, marginBottom: 12 }}>{error}</div>}
      {team.map(p => (
        <div key={p.id} style={card}>
          <div style={{ fontWeight: 700 }}>{p.name || p.email}</div>
          <div style={{ ...muted, marginBottom: 8 }}>{p.email}</div>
          {modules.map(m => {
            const pr = p.progress[m.id]
            return (
              <div key={m.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap', padding: '8px 0', borderTop: '1px solid #f2f2f7' }}>
                <span style={{ fontSize: 14 }}>{m.title}</span>
                <span style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
                  <Badge ok={pr.passed}>{pr.passed ? 'Quiz gehaald' : pr.score === null ? 'Nog niet gedaan' : `${pr.score}/${pr.total}`}</Badge>
                  {p.id !== me && m.practical && <label style={{ ...muted, display: 'flex', gap: 6, cursor: 'pointer' }} title={m.practical}>
                    <input type="checkbox" checked={!!pr.signed_by} onChange={e => toggle(p, m, e.target.checked)} />
                    {pr.signed_by ? `Praktijk: ${pr.signed_by}` : 'Praktijk aftekenen'}
                  </label>}
                </span>
              </div>
            )
          })}
        </div>
      ))}
    </div>
  )
}

export default function Academy({ standalone, onLogout }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [open, setOpen] = useState(null)
  const [tab, setTab] = useState('mine')

  const load = () => api.academy().then(setData).catch(e => setError(e.message))
  useEffect(() => { load() }, [])

  const module = data?.modules.find(m => m.id === open)
  const testable = data ? data.modules.filter(m => m.questions.length) : []
  const done = testable.filter(m => data.progress[m.id].passed && (!m.practical || data.progress[m.id].signed_by)).length

  return (
    <div className={standalone ? undefined : 'academy-in-portal'} style={{ maxWidth: 720, margin: '0 auto', padding: '24px 16px 48px' }}>
      <style>{`@media (max-width: 768px) { .academy-in-portal { padding-top: 68px !important } }`}</style>
      {standalone && (
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 24 }}>
          <div style={{ fontWeight: 800, letterSpacing: '-0.02em' }}>MIXMATE <span style={{ color: '#6e6e73', fontWeight: 600 }}>Academy</span></div>
          <button style={btn(false)} onClick={onLogout}>Uitloggen</button>
        </div>
      )}

      {error && <div style={card}>{error}</div>}
      {!data && !error && <div style={muted}>Laden…</div>}

      {data && module && (
        <Module module={module} progress={data.progress[module.id]} onBack={() => setOpen(null)} onDone={load} />
      )}

      {data && !module && (
        <>
          <h1 style={{ fontSize: 28, fontWeight: 700, margin: '0 0 4px' }}>Academy</h1>
          <div style={{ ...muted, marginBottom: 16 }}>Proefversie · {done} van {testable.length} modules met quiz afgerond</div>
          {data.is_manager && (
            <div style={{ display: 'flex', gap: 8, marginBottom: 16 }}>
              <button style={btn(tab === 'mine')} onClick={() => setTab('mine')}>Mijn modules</button>
              <button style={btn(tab === 'team')} onClick={() => setTab('team')}>Team</button>
            </div>
          )}
          {tab === 'team' ? <Team modules={testable} me={data.me} /> : data.modules.map(m => {
            const pr = data.progress[m.id]
            return (
              <div key={m.id} style={card}>
                <div style={{ fontSize: 18, fontWeight: 700 }}>{m.title}</div>
                <div style={{ ...muted, margin: '4px 0 12px' }}>{m.summary} · ongeveer {m.minutes} min</div>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 12 }}>
                  <Badge ok={pr.passed}>{!m.questions.length ? 'In opbouw' : pr.passed ? '✓ Quiz gehaald' : 'Quiz open'}</Badge>
                  {m.practical && <Badge ok={!!pr.signed_by}>{pr.signed_by ? `✓ Praktijk afgetekend door ${pr.signed_by}` : 'Praktijk nog niet afgetekend'}</Badge>}
                </div>
                {m.practical && <div style={{ ...muted, marginBottom: 12 }}>Praktijk: {m.practical}</div>}
                <button style={btn(true)} onClick={() => setOpen(m.id)}>{pr.passed ? 'Nog eens bekijken' : 'Start'}</button>
              </div>
            )
          })}
        </>
      )}
    </div>
  )
}
