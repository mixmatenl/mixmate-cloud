import React, { useState } from 'react'
import { api } from '../api.js'

const FIELDS = [
  ['employer', 'Werkgever (statutaire naam)', 'text', 'MIXMATE B.V.'],
  ['kvk', 'KvK-nummer werkgever', 'text'],
  ['name', 'Volledige naam medewerker', 'text'],
  ['birth_date', 'Geboortedatum', 'date'],
  ['address', 'Adres en woonplaats', 'text'],
  ['function', 'Functie', 'text'],
  ['manager', 'Leidinggevende', 'select', 'Henk', ['Henk', 'Robin', 'Benjamin']],
  ['start_date', 'Ingangsdatum', 'date'],
  ['end_date', 'Einddatum (leeg = onbepaalde tijd)', 'date'],
  ['trial_months', 'Proeftijd in maanden (0, 1 of 2)', 'number', '0'],
  ['hours_per_week', 'Uren per week', 'number'],
  ['salary_month', 'Brutosalaris per maand (€)', 'text'],
  ['holiday_days', 'Vakantiedagen per jaar', 'number'],
  ['pension', 'Pensioen (volledige zin)', 'text'],
  ['commission', 'Bonus of provisie (volledige zin, mag leeg)', 'text'],
  ['cao', 'Cao (leeg = geen cao)', 'text'],
]
const PERSONAL = ['name', 'birth_date', 'address']          // leeg = de medewerker vult het zelf in
const OPTIONAL = ['end_date', 'commission', 'cao', ...PERSONAL]

export default function ContractForm({ personId, personName, onSent }) {
  const [f, setF] = useState(() => ({ ...Object.fromEntries(FIELDS.map(([k, , , d]) => [k, d || ''])), name: personName || '' }))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [url, setUrl] = useState(null)
  const complete = FIELDS.every(([k]) => OPTIONAL.includes(k) || String(f[k]).trim())
  const set = k => e => { setF({ ...f, [k]: e.target.value }); setUrl(null) }   // gewijzigd = opnieuw een voorbeeld bekijken

  async function run(fn) {
    setBusy(true); setError(null)
    try { await fn() } catch (e) { setError(e.message) } finally { setBusy(false) }
  }
  const preview = () => run(async () => setUrl(URL.createObjectURL(await api.previewContract(personId, { fields: f }))))
  const send = () => run(async () => {
    if (!window.confirm(`Arbeidsovereenkomst naar ${personName} sturen om te ondertekenen?`)) return
    const d = await api.sendContract(personId, { fields: f })
    setUrl(null); onSent(d)
  })

  return (
    <div className="ac-box">
      <b>Arbeidsovereenkomst opstellen</b>
      {FIELDS.map(([k, label, type, , options]) => (
        <label key={k} style={{ display: 'block' }}>
          <span className="ac-muted">{label}{PERSONAL.includes(k) ? ' — leeg laten mag, de medewerker vult het dan zelf in' : ''}</span>
          {type === 'select'
            ? <select className="ac-input" value={f[k]} onChange={set(k)}>{options.map(o => <option key={o}>{o}</option>)}</select>
            : <input className="ac-input" type={type} value={f[k]} onChange={set(k)} />}
        </label>
      ))}
      {error && <div className="ac-feedback bad">{error}</div>}
      <button type="button" className="ac-btn ghost" disabled={!complete || busy} onClick={preview}>Voorbeeld bekijken</button>
      {url && <iframe title="Voorbeeld" src={url} style={{ width: '100%', height: '65vh', border: '1px solid #e5e5ea', borderRadius: 12 }} />}
      <button type="button" className="ac-btn" disabled={!url || busy} onClick={send}>Versturen ter ondertekening</button>
    </div>
  )
}
