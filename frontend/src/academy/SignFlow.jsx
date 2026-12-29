import React, { useEffect, useRef, useState } from 'react'
import { api } from '../api.js'

/*
 * Ondertekenen met identiteitscontrole, overgenomen van de artiestencontracten van BASSLINE. Alles met beelden gebeurt op
 * het apparaat: de foto van het ID en de camerabeelden worden niet verstuurd of opgeslagen; alleen de uitkomst gaat mee.
 */

const MAX_DISTANCE = 0.55
const MODELS = '/models/face'
const FLASH_COLORS = ['#ff0000', '#00ff00', '#0000ff']
const FLASH_STEPS = 8
const FLASH_PASS = 0.75

let loading = null
function loadFaceApi() {
  loading ??= (async () => {
    const faceapi = await import('@vladmandic/face-api')
    await faceapi.tf.setBackend('webgl').catch(() => faceapi.tf.setBackend('cpu'))
    await faceapi.tf.ready()
    await Promise.all([faceapi.nets.tinyFaceDetector.loadFromUri(MODELS), faceapi.nets.faceLandmark68Net.loadFromUri(MODELS), faceapi.nets.faceRecognitionNet.loadFromUri(MODELS)])
    return faceapi
  })().catch(e => { loading = null; throw e })
  return loading
}

const wipeCanvas = c => { c.getContext('2d')?.clearRect(0, 0, c.width, c.height); c.width = 0; c.height = 0 }
const dist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y)
/** Hoe ver de ogen open zijn (eye aspect ratio). */
const ear = p => { const e = i => (dist(p[i + 1], p[i + 5]) + dist(p[i + 2], p[i + 4])) / (2 * dist(p[i], p[i + 3])); return (e(36) + e(42)) / 2 }
/** Waar de neus zit tussen de buitenste ooghoeken: 0,5 = recht vooruit. */
const yaw = p => (p[30].x - p[36].x) / (p[45].x - p[36].x || 1)
const euclid = (a, b) => Math.sqrt(a.reduce((s, v, i) => s + (v - b[i]) ** 2, 0))
const median = xs => [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)]
const wait = ms => new Promise(r => setTimeout(r, ms))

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
    c.lineWidth = 3; c.lineCap = 'round'; c.strokeStyle = '#1d1d1f'
    c.beginPath(); c.moveTo(...last.current); c.lineTo(...p); c.stroke()
    length.current += Math.hypot(p[0] - last.current[0], p[1] - last.current[1])
    last.current = p
  }
  const end = () => { drawing.current = false; onChange(length.current > 80 ? ref.current.toDataURL('image/png') : '') }
  return (
    <div>
      <canvas ref={ref} width={600} height={200} aria-label="Handtekeningvak"
        style={{ width: '100%', border: '1px dashed #c7c7cc', borderRadius: 12, touchAction: 'none', background: '#fff', cursor: 'crosshair' }}
        onPointerDown={e => { drawing.current = true; last.current = point(e); e.currentTarget.setPointerCapture(e.pointerId) }}
        onPointerMove={move} onPointerUp={end} onPointerCancel={end} />
      <button type="button" className="ac-btn ghost" onClick={() => { ref.current.getContext('2d').clearRect(0, 0, 600, 200); length.current = 0; onChange('') }}>Opnieuw tekenen</button>
    </div>
  )
}

/** Het contract zelf; je kunt pas akkoord geven als de laatste regel in beeld is geweest. */
function Contract({ sections, onRead }) {
  const end = useRef(null)
  useEffect(() => {
    const io = new IntersectionObserver(es => { if (es.some(e => e.isIntersecting)) { onRead(); io.disconnect() } })
    io.observe(end.current)
    return () => io.disconnect()
  }, [])
  return (
    <div className="ac-card">
      {sections.map(s => (
        <section key={s.title}>
          <h3 style={{ fontSize: 16, margin: '18px 0 8px' }}>{s.title}</h3>
          {s.paragraphs.map((p, i) => <p key={i} style={{ lineHeight: 1.65, margin: '0 0 8px' }}>{p}</p>)}
        </section>
      ))}
      <div ref={end} style={{ height: 1 }} />
    </div>
  )
}

export default function SignFlow({ doc, onSigned }) {
  const [step, setStep] = useState('intro')
  const [read, setRead] = useState(!doc.sections)
  const [agree, setAgree] = useState(false)
  const [consent, setConsent] = useState(false)
  const [name, setName] = useState('')
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(null)
  const [live, setLive] = useState({ face: false, left: false, right: false })
  const [result, setResult] = useState(null)
  const [flash, setFlash] = useState(null)
  const [flashFailed, setFlashFailed] = useState(false)
  const [drawn, setDrawn] = useState('')
  const [code, setCode] = useState('')
  const [ticket, setTicket] = useState('')
  const video = useRef(null)
  const canvas = useRef(null)
  const stream = useRef(null)
  const idDescriptor = useRef(null)
  const run = useRef(0)                 // hoogt op bij annuleren, zodat een lopende controle stopt
  const retryFlash = useRef(null)

  /** Camera uit en alle beelden en kenmerken wissen. */
  function wipe(keepId = false) {
    run.current++
    stream.current?.getTracks().forEach(t => t.stop())
    stream.current = null
    if (video.current) video.current.srcObject = null
    if (canvas.current) wipeCanvas(canvas.current)
    if (!keepId) idDescriptor.current = null
  }
  useEffect(() => () => wipe(), [])

  async function camera(facingMode) {
    wipe(true)
    try {
      stream.current = await navigator.mediaDevices.getUserMedia({ video: { facingMode, width: { ideal: 1280 }, height: { ideal: 720 } }, audio: false })
    } catch {
      throw new Error('Geen toegang tot de camera. Sta de camera toe in je browser en probeer het opnieuw.')
    }
    for (let i = 0; i < 40 && !video.current; i++) await wait(25)   // het videobeeld staat er pas na de stapwissel
    if (!video.current) throw new Error('De camera kon niet worden gestart.')
    video.current.srcObject = stream.current
    await video.current.play()
  }

  async function guard(label, fn) {
    setError(null); setBusy(label)
    try { await fn() } catch (e) { setError(e.message) } finally { setBusy(null) }
  }

  const start = () => guard('Beveiligde controle laden…', async () => {
    const { ticket } = await api.startSigning(doc.id)
    setTicket(ticket)
    await loadFaceApi()
    setStep('id')
    await camera('environment')
  })

  /** Zoekt het gezicht op het identiteitsbewijs; het beeld zelf wordt daarna meteen gewist. */
  async function readId(source, w, h) {
    const faceapi = await loadFaceApi()
    const c = canvas.current
    c.width = w; c.height = h
    c.getContext('2d').drawImage(source, 0, 0, w, h)
    const found = await faceapi.detectSingleFace(c, new faceapi.TinyFaceDetectorOptions({ inputSize: 608, scoreThreshold: 0.35 }))
    if (!found) { wipeCanvas(c); throw new Error('Geen pasfoto gevonden. Houd je identiteitsbewijs dichtbij, recht en goed verlicht in beeld, zonder schittering.') }
    // Een pasfoto op een ID is klein: een gezicht dat een groot deel van het beeld vult, is geen identiteitsbewijs.
    if (found.box.width > w * 0.28) { wipeCanvas(c); throw new Error('Dit lijkt geen identiteitsbewijs. Houd de voorkant van je ID-kaart, paspoort of rijbewijs in beeld, niet je gezicht.') }
    const b = found.box, pad = b.width * 0.6
    const sx = Math.max(0, b.x - pad), sy = Math.max(0, b.y - pad), sw = Math.min(w - sx, b.width + pad * 2), sh = Math.min(h - sy, b.height + pad * 2)
    const crop = document.createElement('canvas')
    const k = 480 / Math.max(sw, sh)
    crop.width = Math.round(sw * k); crop.height = Math.round(sh * k)
    crop.getContext('2d').drawImage(c, sx, sy, sw, sh, 0, 0, crop.width, crop.height)
    wipeCanvas(c)
    const d = await faceapi.detectSingleFace(crop, new faceapi.TinyFaceDetectorOptions({ inputSize: 416, scoreThreshold: 0.3 })).withFaceLandmarks().withFaceDescriptor()
    wipeCanvas(crop)
    if (!d) throw new Error('De pasfoto is niet scherp genoeg. Houd je identiteitsbewijs iets dichterbij en stil.')
    idDescriptor.current = d.descriptor
  }

  const captureId = () => guard('Identiteitsbewijs controleren…', async () => {
    await readId(video.current, video.current.videoWidth, video.current.videoHeight)
    await startFace()
  })
  const uploadId = file => guard('Identiteitsbewijs controleren…', async () => {
    const bmp = await createImageBitmap(file)
    const scale = Math.min(1, 1600 / Math.max(bmp.width, bmp.height))
    await readId(bmp, Math.round(bmp.width * scale), Math.round(bmp.height * scale))
    bmp.close()
    await startFace()
  })

  /** Live gezicht: hoofd draaien en kleurflitsen (echtheidscontrole), en vergelijken met de pasfoto. */
  async function startFace() {
    setStep('face'); setFlashFailed(false)
    setLive({ face: false, left: false, right: false })
    await camera('user')
    const faceapi = await loadFaceApi()
    const mine = run.current
    const distances = []
    let left = false, right = false, frames = 0, box = null
    const done = (distance, flashScore) => { wipe(); setResult({ distance, frames, flashScore }); setStep('done') }
    const tick = async () => {
      const v = video.current
      if (mine !== run.current || !v) return
      const d = await faceapi.detectSingleFace(v, new faceapi.TinyFaceDetectorOptions({ inputSize: 320, scoreThreshold: 0.5 })).withFaceLandmarks().withFaceDescriptor()
      if (mine !== run.current) return
      if (d) {
        frames++
        box = d.detection.box
        const p = d.landmarks.positions, y = yaw(p)
        if (y < 0.36) left = true
        if (y > 0.64) right = true
        if (y > 0.42 && y < 0.58 && ear(p) > 0.22 && idDescriptor.current) distances.push(euclid(d.descriptor, idDescriptor.current))
      }
      setLive({ face: !!d, left, right })
      if (left && right && distances.length >= 5 && box) {
        const distance = median(distances.slice(-15))
        const attempt = async () => {
          setFlashFailed(false)
          const score = await colorChallenge(box)
          if (mine !== run.current) return
          if (score < FLASH_PASS) setFlashFailed(true)
          else done(distance, score)
        }
        retryFlash.current = attempt
        await attempt()
        return
      }
      requestAnimationFrame(tick)
    }
    requestAnimationFrame(tick)
  }

  /** Het scherm toont een willekeurige reeks felle kleuren; de camera meet of het gezicht ze in die volgorde weerkaatst. */
  async function colorChallenge(box) {
    const v = video.current
    const sc = 160 / v.videoWidth
    const off = document.createElement('canvas')
    off.width = 160; off.height = Math.round(v.videoHeight * sc)
    const g = off.getContext('2d', { willReadFrequently: true })
    const rx = Math.round((box.x + box.width * 0.25) * sc), ry = Math.round((box.y + box.height * 0.2) * sc)
    const rw = Math.max(4, Math.round(box.width * 0.5 * sc)), rh = Math.max(4, Math.round(box.height * 0.6 * sc))
    const sample = () => {
      g.drawImage(v, 0, 0, off.width, off.height)
      const px = g.getImageData(rx, ry, rw, rh).data
      let r = 0, gg = 0, b = 0
      for (let i = 0; i < px.length; i += 4) { r += px[i]; gg += px[i + 1]; b += px[i + 2] }
      const sum = r + gg + b || 1
      return [r / sum, gg / sum, b / sum]
    }
    const avg = async n => {
      const acc = [0, 0, 0]
      for (let i = 0; i < n; i++) { sample().forEach((x, j) => { acc[j] += x }); await wait(40) }
      return acc.map(x => x / n)
    }
    const seq = []
    while (seq.length < FLASH_STEPS) { const c = Math.floor(Math.random() * 3); if (c !== seq.at(-1)) seq.push(c) }
    setFlash('#808080')
    await wait(500)
    const base = await avg(5)
    let correct = 0
    for (const c of seq) {
      setFlash(FLASH_COLORS[c])
      await wait(380)
      const delta = (await avg(4)).map((x, i) => x - base[i])
      if (delta.indexOf(Math.max(...delta)) === c) correct++
    }
    setFlash(null)
    wipeCanvas(off)
    return correct / seq.length
  }

  async function sign(e) {
    e.preventDefault()
    await guard('Ondertekenen…', async () => {
      try {
        await api.signDocument(doc.id, { name, agree: true, signature: drawn, code, ticket, verification: result })
      } catch (err) { setCode(''); throw err }
      onSigned()
    })
  }

  function restart() { wipe(); setResult(null); setError(null); setDrawn(''); setCode(''); setFlash(null); setStep('intro') }

  const matched = result && result.distance <= MAX_DISTANCE
  const at = ['intro', 'id', 'face', 'done', 'code'].indexOf(step)
  const fullName = name.trim().split(/\s+/).length >= 2
  const fileInput = <input type="file" accept="image/*" hidden disabled={!!busy} onChange={e => { const f = e.target.files?.[0]; e.target.value = ''; if (f) uploadId(f) }} />

  return (
    <div>
      {doc.sections && step === 'intro' && <Contract sections={doc.sections} onRead={() => setRead(true)} />}
      <div className="ac-box">
        <div className="ac-kicker">Teken: {doc.title}</div>
        <div className="ac-nav">{['Akkoord', 'ID', 'Gezicht', 'Teken', 'Code'].map((l, i) => <span key={l} className={`ac-badge ${at >= i ? 'good' : ''}`}>{i + 1}. {l}</span>)}</div>

        {step === 'intro' && (<>
          <input className="ac-input" placeholder="Voornamen en achternaam, zoals op je ID" value={name} onChange={e => setName(e.target.value)} autoComplete="name" />
          <label style={{ display: 'flex', gap: 10 }}>
            <input type="checkbox" checked={agree} disabled={!read} onChange={e => setAgree(e.target.checked)} />
            <span>Ik heb “{doc.title}” helemaal gelezen en ga ermee akkoord.{!read && <em style={{ display: 'block' }}>Lees eerst het hele contract hierboven, tot en met de laatste regel.</em>}</span>
          </label>
          <label style={{ display: 'flex', gap: 10 }}>
            <input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} />
            <span>Ik geef toestemming voor de identiteitscontrole. Mijn identiteitsbewijs en gezicht worden op dit apparaat vergeleken; de beelden worden niet verstuurd en niet opgeslagen. Alleen de uitkomst wordt bij de ondertekening vastgelegd.</span>
          </label>
          <button type="button" className="ac-btn" disabled={!agree || !consent || !fullName || !!busy} onClick={start}>{busy || 'Start identiteitscontrole'}</button>
        </>)}

        {(step === 'id' || step === 'face') && (<>
          <p>{step === 'id' ? 'Houd de voorkant van je ID-kaart, paspoort of rijbewijs recht in beeld, met de pasfoto goed zichtbaar.' : 'Kijk recht in de camera en draai je hoofd langzaam naar links en naar rechts. Daarna flitst het scherm een paar kleuren.'}</p>
          <video ref={video} playsInline muted style={{ width: '100%', maxWidth: step === 'face' ? 360 : 560, borderRadius: 16, background: '#000', margin: '0 auto', display: 'block', transform: step === 'face' ? 'scaleX(-1)' : 'none' }} />
          {step === 'id' ? (<div className="ac-nav">
            <button type="button" className="ac-btn" disabled={!!busy} onClick={captureId}>{busy || 'Foto maken'}</button>
            <label className="ac-btn ghost">Of kies een foto van je ID{fileInput}</label>
          </div>) : (<ul className="ac-list">
            <li>{live.face ? '✓' : '○'} Gezicht in beeld</li>
            <li>{live.left && live.right ? '✓' : '○'} Hoofd naar links en rechts</li>
            <li>○ Kleurflitsen: houd je scherm recht voor je gezicht</li>
          </ul>)}
          {flashFailed && <div className="ac-feedback bad">De kleurflitsen werden niet goed herkend. Zet je scherm op volle helderheid en zit iets minder fel verlicht.
            <button type="button" className="ac-btn" onClick={() => retryFlash.current?.()}>Opnieuw</button></div>}
        </>)}

        {step === 'done' && (matched ? (<>
          <p>Je gezicht komt overeen met je identiteitsbewijs ({Math.round((1 - result.distance) * 100)}%). De beelden zijn gewist. Zet nu je handtekening met je vinger of muis.</p>
          <SignaturePad onChange={setDrawn} />
          <button type="button" className="ac-btn" disabled={!drawn} onClick={() => { setError(null); setStep('code') }}>Verder naar bevestigen</button>
        </>) : (<>
          <p>Je gezicht komt niet voldoende overeen met de pasfoto. Probeer het met meer licht en zonder bril of pet.</p>
          <button type="button" className="ac-btn" onClick={restart}>Opnieuw proberen</button>
        </>))}

        {step === 'code' && (
          <form onSubmit={sign} className="ac-box">
            <p>Vul de code van 6 cijfers uit je authenticator-app in. Na het tekenen wordt het contract met een zegel vastgezet.</p>
            <input className="ac-input" inputMode="numeric" autoComplete="one-time-code" placeholder="Code" value={code} onChange={e => setCode(e.target.value.replace(/\D/g, '').slice(0, 6))} />
            <button type="submit" className="ac-btn" disabled={code.length !== 6 || !!busy}>{busy || `Onderteken als ${name.trim()}`}</button>
          </form>
        )}

        {error && <div className="ac-feedback bad" role="alert">{error}</div>}
        {step !== 'intro' && <button type="button" className="ac-btn ghost" onClick={restart}>Annuleren</button>}
        <canvas ref={canvas} hidden />
      </div>
      {flash && (
        <div style={{ position: 'fixed', inset: 0, zIndex: 3000, background: flash, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
          <p style={{ background: 'rgba(0,0,0,.75)', color: '#fff', padding: '12px 24px', borderRadius: 14, fontSize: 24 }}>Stilhouden</p>
        </div>
      )}
    </div>
  )
}
