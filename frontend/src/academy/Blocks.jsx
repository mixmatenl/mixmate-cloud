import React, { useState } from 'react'
import Anim from './Anim.jsx'

// Oefenblokken melden via onDone() dat ze klaar zijn; "Volgende" wacht daarop.
export const INTERACTIVE = ['order', 'choice']

function Cards({ items }) {
  const [open, setOpen] = useState({})
  return (
    <div className="ac-cards">
      {items.map(([front, back], i) => (
        <button key={front} type="button" className={`ac-flip ${open[i] ? 'on' : ''}`} onClick={() => setOpen(o => ({ ...o, [i]: !o[i] }))} aria-expanded={!!open[i]}>
          <span className="ac-face ac-front"><b>{front}</b><small>Tik om te draaien</small></span>
          <span className="ac-face ac-back">{back}</span>
        </button>
      ))}
    </div>
  )
}

function Steps({ items }) {
  const [i, setI] = useState(0)
  return (
    <div className="ac-box">
      <div className="ac-dots">
        {items.map(([t], n) => <button key={t} type="button" className={n === i ? 'on' : n < i ? 'seen' : ''} onClick={() => setI(n)} aria-label={t}>{n + 1}</button>)}
      </div>
      <div key={i} className="ac-enter">
        <b>{items[i][0]}</b>
        <p>{items[i][1]}</p>
      </div>
      <button type="button" className="ac-btn ghost" onClick={() => setI((i + 1) % items.length)}>{i === items.length - 1 ? 'Opnieuw' : 'Volgende stap'}</button>
    </div>
  )
}

// Vaste, gehusselde beginvolgorde (nooit al goed)
const scramble = items => [...items.slice(1).reverse(), items[0]]

function Order({ prompt, items, onDone }) {
  const [list, setList] = useState(() => scramble(items))
  const [state, setState] = useState(null)
  const move = (i, d) => { const n = [...list]; [n[i], n[i + d]] = [n[i + d], n[i]]; setList(n); setState(null) }
  const check = () => { const ok = list.every((x, i) => x === items[i]); setState(ok); if (ok) onDone() }
  return (
    <div className="ac-box">
      <div className="ac-kicker">Oefening</div>
      <b>{prompt}</b>
      {list.map((x, i) => (
        <div key={x} className={`ac-row ${state === true ? 'good' : ''}`}>
          <span className="ac-num">{i + 1}</span><span style={{ flex: 1 }}>{x}</span>
          <button type="button" aria-label="Omhoog" disabled={i === 0 || state === true} onClick={() => move(i, -1)}>↑</button>
          <button type="button" aria-label="Omlaag" disabled={i === list.length - 1 || state === true} onClick={() => move(i, 1)}>↓</button>
        </div>
      ))}
      {state !== true && <button type="button" className="ac-btn ghost" onClick={check}>Controleer</button>}
      {state !== null && <div className={`ac-feedback ${state ? 'good' : 'bad'}`}>{state ? 'Helemaal goed.' : 'Nog niet. Schuif de stappen en probeer het opnieuw.'}</div>}
    </div>
  )
}

function Choice({ q, options, onDone }) {
  const [picked, setPicked] = useState(null)
  return (
    <div className="ac-box">
      <div className="ac-kicker">Praktijksituatie</div>
      <b>{q}</b>
      {options.map(([label, , ok], i) => (
        <button key={label} type="button" className={`ac-option ${picked === i ? (ok ? 'good' : 'bad') : ''}`}
          onClick={() => { setPicked(i); if (ok) onDone() }}>{label}</button>
      ))}
      {picked !== null && <div key={picked} className={`ac-feedback ac-enter ${options[picked][2] ? 'good' : 'bad'}`}>{options[picked][1]}</div>}
    </div>
  )
}

function Calc() {
  const [sec, setSec] = useState(10)
  const [ml, setMl] = useState(350)
  const rate = ml / sec
  return (
    <div className="ac-box">
      <div className="ac-kicker">Probeer het zelf</div>
      <b>Kalibratierekenaar</b>
      <label>Looptijd: {sec} seconden<input type="range" min="3" max="15" value={sec} onChange={e => setSec(+e.target.value)} /></label>
      <label>Gemeten in de maatbeker: {ml} ml<input type="range" min="50" max="600" step="5" value={ml} onChange={e => setMl(+e.target.value)} /></label>
      <div className="ac-big">{rate.toFixed(1)} ml per seconde</div>
      <small>Voor 50 ml draait deze pomp dan {(50 / rate).toFixed(1)} seconden. Een afleesfout van 5 ml is bij deze meting {(5 / ml * 100).toFixed(1)}%.</small>
    </div>
  )
}

export default function Block({ b, onDone }) {
  if (b.t === 'heading') return <h3 className="ac-h3">{b.text}</h3>
  if (b.t === 'text') return <p className="ac-text">{b.text}</p>
  if (b.t === 'list') return (
    <ul className="ac-list">
      {b.items.map(x => <li key={x} className={x.startsWith('NOG IN TE VULLEN') ? 'todo' : ''}>{x}</li>)}
    </ul>
  )
  if (b.t === 'callout') return <div className={`ac-callout ${b.kind}`}><b>{b.kind === 'warn' ? 'Let op' : b.kind === 'tip' ? 'Tip' : 'In opbouw'}</b>{b.text}</div>
  if (b.t === 'anim') return <figure className="ac-figure"><Anim name={b.name} /><figcaption>{b.caption}</figcaption></figure>
  if (b.t === 'cards') return <Cards items={b.items} />
  if (b.t === 'steps') return <Steps items={b.items} />
  if (b.t === 'order') return <Order prompt={b.prompt} items={b.items} onDone={onDone} />
  if (b.t === 'choice') return <Choice q={b.q} options={b.options} onDone={onDone} />
  if (b.t === 'calc') return <Calc />
  return null
}
