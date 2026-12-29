import React, { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'

const when = v => v ? new Date(v.endsWith('Z') ? v : v + 'Z').toLocaleString('nl-NL', { dateStyle: 'long', timeStyle: 'short' }) : ''

/** Toont de PDF in een venster op dezelfde pagina (een nieuw tabblad wordt op telefoons vaak geblokkeerd). */
function useViewer(onError, onOpened) {
  const [url, setUrl] = useState(null)
  useEffect(() => () => { if (url) URL.revokeObjectURL(url) }, [url])
  const open = async id => {
    try { setUrl(URL.createObjectURL(await api.documentFile(id))); onOpened?.() }
    catch (e) { onError(e.message) }
  }
  const view = url && (
    <div className="ac-card ac-enter">
      <div className="ac-nav" style={{ justifyContent: 'space-between', marginBottom: 12 }}>
        <a className="ac-btn ghost" href={url} download="document.pdf">Downloaden</a>
        <button type="button" className="ac-btn ghost" onClick={() => setUrl(null)}>Sluiten</button>
      </div>
      <iframe title="Document" src={url} style={{ width: '100%', height: '70vh', border: '1px solid #e5e5ea', borderRadius: 12 }} />
    </div>
  )
  return [open, view]
}

function SignaturePad({ onChange }) {
  const ref = useRef(null)
  const drawing = useRef(false)
  const length = useRef(0)
  const last = useRef(null)
  const point = e => {
    const r = ref.current.getBoundingClientRect()
    return [(e.clientX - r.left) * ref.current.width / r.width, (e.clientY - r.top) * ref.current.height / r.height]
  }
  const move = e => {
    if (!drawing.current) return
    const c = ref.current.getContext('2d'), p = point(e)
    c.lineWidth = 2.5; c.lineCap = 'round'; c.strokeStyle = '#1d1d1f'
    c.beginPath(); c.moveTo(...last.current); c.lineTo(...p); c.stroke()
    length.current += Math.hypot(p[0] - last.current[0], p[1] - last.current[1])
    last.current = p
  }
  const end = () => {
    drawing.current = false
    onChange(length.current > 80 ? ref.current.toDataURL('image/png') : '')   // een stipje is geen handtekening
  }
  return (
    <div>
      <canvas ref={ref} width={600} height={180} aria-label="Handtekeningvak"
        style={{ width: '100%', border: '1px dashed #c7c7cc', borderRadius: 12, touchAction: 'none', background: '#fff', cursor: 'crosshair' }}
        onPointerDown={e => { drawing.current = true; last.current = point(e); e.currentTarget.setPointerCapture(e.pointerId) }}
        onPointerMove={move} onPointerUp={end} onPointerCancel={end} />
      <button type="button" className="ac-btn ghost" onClick={() => { ref.current.getContext('2d').clearRect(0, 0, 600, 180); length.current = 0; onChange('') }}>Wissen</button>
    </div>
  )
}

function SignForm({ doc, onSigned }) {
  const [name, setName] = useState('')
  const [agree, setAgree] = useState(false)
  const [signature, setSignature] = useState('')
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const ready = name.trim().length >= 3 && agree && signature && code.length === 6

  async function submit(e) {
    e.preventDefault(); setBusy(true); setError(null)
    try { await api.signDocument(doc.id, { name, agree, signature, code }); onSigned() }
    catch (err) { setError(err.message); setCode('') } finally { setBusy(false) }
  }

  return (
    <form className="ac-box" onSubmit={submit}>
      <div className="ac-kicker">Ondertekenen</div>
      <input className="ac-input" placeholder="Je volledige naam" value={name} onChange={e => setName(e.target.value)} autoComplete="name" />
      <label style={{ display: 'flex', gap: 10, alignItems: 'flex-start' }}>
        <input type="checkbox" checked={agree} onChange={e => setAgree(e.target.checked)} />
        <span>Ik heb “{doc.title}” helemaal gelezen en ga ermee akkoord.</span>
      </label>
      <span className="ac-muted">Zet hieronder je handtekening met je vinger of muis.</span>
      <SignaturePad onChange={setSignature} />
      <input className="ac-input" inputMode="numeric" autoComplete="one-time-code" placeholder="Code uit je authenticator-app" value={code}
        onChange={e => setCode(e.target.value.replace(/\D/g, '').slice(0, 6))} />
      {error && <div className="ac-feedback bad">{error}</div>}
      <button type="submit" className="ac-btn" disabled={!ready || busy}>{busy ? 'Bezig…' : 'Definitief ondertekenen'}</button>
    </form>
  )
}

function Proof({ data, onClose }) {
  return (
    <div className="ac-card ac-enter">
      <h2 style={{ fontSize: 18 }}>Bewijs van ondertekening</h2>
      <ul className="ac-list">
        <li>Document: {data.title} ({data.filename})</li>
        <li>Ondertekend door: {data.signed_name} ({data.signed_email})</li>
        <li>Moment: {when(data.signed_at)}</li>
        <li>Bevestigd met een code uit de authenticator-app</li>
        <li>IP-adres: {data.signed_ip}</li>
        <li style={{ wordBreak: 'break-all' }}>Apparaat: {data.signed_agent}</li>
        <li style={{ wordBreak: 'break-all' }}>Vingerafdruk van het bestand (SHA-256): {data.sha256}</li>
      </ul>
      <img src={data.signature} alt="Handtekening" style={{ maxWidth: 320, width: '100%', border: '1px solid #e5e5ea', borderRadius: 10 }} />
      <div className="ac-nav" style={{ marginTop: 12 }}>
        <button type="button" className="ac-btn ghost" onClick={() => window.print()}>Afdrukken of bewaren als PDF</button>
        <button type="button" className="ac-btn ghost" onClick={onClose}>Sluiten</button>
      </div>
    </div>
  )
}

/** Zonder personId: het eigen dossier (met ondertekenen). Met personId: het beheer door HR. */
export default function Dossier({ personId, personName }) {
  const [docs, setDocs] = useState(null)
  const [msg, setMsg] = useState(null)
  const [signing, setSigning] = useState(null)
  const [proof, setProof] = useState(null)
  const [title, setTitle] = useState('')
  const [file, setFile] = useState(null)
  const [needs, setNeeds] = useState(true)
  const [busy, setBusy] = useState(false)
  const fail = text => setMsg({ text })
  const load = () => (personId ? api.teamDocuments(personId) : api.myDocuments()).then(setDocs).catch(e => fail(e.message))
  useEffect(() => { load() }, [personId])
  const [openFile, viewer] = useViewer(fail, () => { if (!personId) load() })

  async function upload(e) {
    e.preventDefault()
    const form = e.target
    setBusy(true); setMsg(null)
    try {
      const d = await api.uploadDocument(personId, file, title, needs)
      setMsg({ ok: true, text: d.mailed ? 'Geüpload en gemaild.' : 'Geüpload, maar de mail is niet verstuurd.' })
      setTitle(''); setFile(null); form.reset(); await load()
    } catch (err) { fail(err.message) } finally { setBusy(false) }
  }

  if (!docs) return <div className="ac-muted">{msg?.text || 'Laden…'}</div>
  return (
    <div>
      {msg && <div className={`ac-feedback ${msg.ok ? 'good' : 'bad'}`} style={{ marginBottom: 12 }}>{msg.text}</div>}
      {personId && (
        <form className="ac-box" onSubmit={upload}>
          <b>Document toevoegen voor {personName}</b>
          <input className="ac-input" placeholder="Titel, bijvoorbeeld Arbeidsovereenkomst" value={title} onChange={e => setTitle(e.target.value)} />
          <input type="file" accept="application/pdf" required onChange={e => setFile(e.target.files[0] || null)} />
          <label><input type="checkbox" checked={needs} onChange={e => setNeeds(e.target.checked)} /> Medewerker moet ondertekenen</label>
          <button type="submit" className="ac-btn" disabled={!file || busy}>{busy ? 'Bezig…' : 'Uploaden en medewerker mailen'}</button>
        </form>
      )}
      {!docs.length && <div className="ac-card ac-muted">Er staan nog geen documenten in {personId ? 'dit' : 'je'} dossier.</div>}
      {docs.map(d => (
        <div key={d.id} className="ac-card">
          <div className="ac-nav" style={{ justifyContent: 'space-between' }}>
            <div>
              <b>{d.title}</b>
              <div className="ac-muted">Toegevoegd {when(d.uploaded_at)} door {d.uploaded_by}</div>
            </div>
            <span className={`ac-badge ${d.signed_at ? 'good' : ''}`}>
              {d.signed_at ? `✓ Ondertekend ${when(d.signed_at)}` : !d.needs_signature ? 'Ter informatie' : d.viewed_at ? 'Gelezen, nog niet ondertekend' : 'Wacht op ondertekening'}
            </span>
          </div>
          <div className="ac-nav" style={{ marginTop: 12 }}>
            <button type="button" className="ac-btn ghost" onClick={() => openFile(d.id)}>Document openen</button>
            {d.signed_at && <button type="button" className="ac-btn ghost" onClick={() => api.documentProof(d.id).then(setProof).catch(e => fail(e.message))}>Bewijs van ondertekening</button>}
            {!personId && d.needs_signature && !d.signed_at && (
              <button type="button" className="ac-btn" disabled={!d.viewed_at} onClick={() => setSigning(d.id)}>{d.viewed_at ? 'Ondertekenen' : 'Lees eerst het document'}</button>
            )}
            {personId && !d.signed_at && (
              <button type="button" className="ac-btn ghost" onClick={() => { if (window.confirm(`“${d.title}” verwijderen?`)) api.deleteDocument(d.id).then(load).catch(e => fail(e.message)) }}>Verwijderen</button>
            )}
          </div>
          {signing === d.id && !d.signed_at && <SignForm doc={d} onSigned={() => { setSigning(null); setMsg({ ok: true, text: 'Ondertekend. Je vindt het bewijs bij het document.' }); load() }} />}
        </div>
      ))}
      {viewer}
      {proof && <Proof data={proof} onClose={() => setProof(null)} />}
    </div>
  )
}
