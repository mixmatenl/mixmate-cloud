import React, { useEffect, useState } from 'react'
import { api } from '../api.js'
import SignFlow from './SignFlow.jsx'
import ContractForm from './ContractForm.jsx'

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

const DETAILS = { name: ['Voornamen en achternaam, zoals op je ID', 'text'], birth_date: ['Geboortedatum', 'date'], address: ['Adres, postcode en woonplaats', 'text'] }

function DetailsForm({ doc, onSaved }) {
  const [values, setValues] = useState({})
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  async function submit(e) {
    e.preventDefault(); setBusy(true); setError(null)
    try { await api.fillDetails(doc.id, values); await onSaved() }
    catch (err) { setError(err.message) } finally { setBusy(false) }
  }
  return (
    <form className="ac-box" onSubmit={submit}>
      <b>Vul eerst je gegevens in</b>
      <span className="ac-muted">Ze komen in het contract. Daarna kun je het lezen en ondertekenen. Klopt er iets niet in de rest van het contract, meld het bij je leidinggevende.</span>
      {doc.missing.map(k => (
        <label key={k} style={{ display: 'block' }}>
          <span className="ac-muted">{DETAILS[k][0]}</span>
          <input className="ac-input" type={DETAILS[k][1]} required value={values[k] || ''} onChange={e => setValues({ ...values, [k]: e.target.value })} />
        </label>
      ))}
      {error && <div className="ac-feedback bad">{error}</div>}
      <button type="submit" className="ac-btn" disabled={busy}>{busy ? 'Bezig…' : 'Opslaan en contract lezen'}</button>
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
        {data.similarity != null && <li>Identiteitscontrole: identiteitsbewijs en gezicht komen overeen ({data.similarity}%)</li>}
        {data.seal && <li style={{ wordBreak: 'break-all' }}>Zegel: {data.seal} {data.seal_ok ? '(klopt)' : '(KLOPT NIET: gewijzigd na het tekenen)'}</li>}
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
      {personId && <ContractForm personId={personId} personName={personName} onSent={d => { setMsg({ ok: true, text: d.mailed ? 'Contract verstuurd.' : 'Contract klaargezet, maar de mail is niet verstuurd.' }); load() }} />}
      {personId && (
        <form className="ac-box" onSubmit={upload}>
          <b>Of zelf een PDF toevoegen voor {personName}</b>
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
              <button type="button" className="ac-btn" disabled={!d.viewed_at && !d.sections} onClick={() => setSigning(d.id)}>{d.viewed_at || d.sections ? 'Lezen en ondertekenen' : 'Lees eerst het document'}</button>
            )}
            {personId && !d.signed_at && (
              <button type="button" className="ac-btn ghost" onClick={() => { if (window.confirm(`“${d.title}” verwijderen?`)) api.deleteDocument(d.id).then(load).catch(e => fail(e.message)) }}>Verwijderen</button>
            )}
          </div>
          {signing === d.id && !d.signed_at && !personId && d.missing?.length > 0 && <DetailsForm doc={d} onSaved={load} />}
          {signing === d.id && !d.signed_at && !(d.missing?.length > 0) && <SignFlow key={d.sha256} doc={d} onSigned={() => { setSigning(null); setMsg({ ok: true, text: 'Ondertekend. Je vindt het bewijs bij het document.' }); load() }} />}
        </div>
      ))}
      {viewer}
      {proof && <Proof data={proof} onClose={() => setProof(null)} />}
    </div>
  )
}
