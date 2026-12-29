import React from 'react'

const ink = '#1d1d1f', soft = '#d8d8de', teal = '#37c2a8', amber = '#f2a93b', blue = '#2f7fe0', gin = '#b9a6dc'
const txt = { fontSize: 12, fill: '#6e6e73', textAnchor: 'middle' }

function Glass({ x, y, className = 'ac-fill', color = teal }) {
  return (
    <g>
      <rect className={className} x={x + 4} y={y + 4} width={52} height={72} rx={6} fill={color} opacity={.85} />
      <path d={`M${x} ${y} L${x + 6} ${y + 80} H${x + 54} L${x + 60} ${y}`} fill="none" stroke={ink} strokeWidth={2.5} strokeLinecap="round" />
    </g>
  )
}
function Reservoir({ x, color, label, className }) {
  return (
    <g>
      <rect x={x - 2} y={26} width={44} height={8} rx={4} fill={ink} />
      <rect className={className} x={x - 8} y={34} width={56} height={62} rx={8} fill={color} />
      <rect x={x - 8} y={34} width={56} height={62} rx={8} fill="none" stroke={ink} strokeWidth={2} />
      <text x={x + 20} y={16} style={txt}>{label}</text>
    </g>
  )
}
const Flow = ({ d, color, delay = 0 }) => (
  <g>
    <path d={d} fill="none" stroke={soft} strokeWidth={7} strokeLinecap="round" />
    <path className="ac-flow" style={{ animationDelay: `${delay}s` }} d={d} fill="none" stroke={color} strokeWidth={4} strokeLinecap="round" />
  </g>
)
const Pump = ({ x, y }) => (
  <g>
    <circle cx={x} cy={y} r={17} fill="#fff" stroke={ink} strokeWidth={2.5} />
    <g className="ac-spin" style={{ transformOrigin: `${x}px ${y}px` }}>
      {[0, 120, 240].map(a => <circle key={a} cx={x + 9 * Math.cos(a * Math.PI / 180)} cy={y + 9 * Math.sin(a * Math.PI / 180)} r={4} fill={ink} />)}
    </g>
  </g>
)

const MODELS = {
  mate1:      { name: 'MATE.1',     cols: 8, rows: 2, co2: false },
  'mate1-co2':{ name: 'MATE.1 + CO2', cols: 8, rows: 2, co2: true },
  'mate1-pro':{ name: 'MATE.1 PRO', cols: 16, rows: 2, co2: true },
  mate2:      { name: 'MATE 2',     cols: 8, rows: 2, co2: true },
  'mate2-pro':{ name: 'MATE 2 PRO', cols: 16, rows: 2, co2: false },
}

export default function Anim({ name }) {
  const [kind, arg] = name.split(':')
  let body = null
  if (kind === 'pour') body = (
    <>
      <Reservoir x={60} color={gin} label="Gin" /><Reservoir x={220} color={amber} label="Limoen" /><Reservoir x={380} color={teal} label="Tonic" />
      <Flow d="M80 96 V140 Q80 160 105 160 H212 Q232 160 232 178" color={gin} />
      <Flow d="M240 96 V176" color={amber} delay={.4} />
      <Flow d="M400 96 V140 Q400 160 375 160 H268 Q248 160 248 178" color={teal} delay={.8} />
      <Pump x={80} y={135} /><Pump x={240} y={135} /><Pump x={400} y={135} />
      <Glass x={210} y={184} />
    </>
  )
  if (kind === 'weigh') body = (
    <>
      <Flow d="M210 20 V95" color={amber} />
      <Glass x={180} y={105} color={amber} />
      <rect x={130} y={188} width={160} height={14} rx={7} fill={ink} />
      <rect x={160} y={205} width={100} height={34} rx={8} fill="#fff" stroke={soft} />
      <text className="ac-count1" x={210} y={228} style={{ ...txt, fontSize: 18, fill: ink, fontWeight: 700 }}>0 g</text>
      <text className="ac-count2" x={210} y={228} style={{ ...txt, fontSize: 18, fill: ink, fontWeight: 700 }}>25 g</text>
      <text className="ac-count3" x={210} y={228} style={{ ...txt, fontSize: 18, fill: ink, fontWeight: 700 }}>50 g ✓</text>
      <text x={370} y={120} style={txt}>Stopt bij het</text><text x={370} y={137} style={txt}>juiste gewicht</text>
    </>
  )
  if (kind === 'calibrate') body = (
    <>
      <Reservoir x={40} color={teal} label="Reservoir" />
      <Flow d="M60 96 V140 Q60 160 90 160 H230 Q252 160 252 120 V100" color={teal} />
      <Pump x={130} y={160} />
      <path d="M270 100 V222 H340 V100" fill="none" stroke={ink} strokeWidth={2.5} />
      <rect className="ac-fill" x={273} y={120} width={64} height={99} fill={teal} opacity={.75} />
      {[0, 1, 2, 3, 4].map(i => <line key={i} x1={340} x2={352} y1={120 + i * 24} y2={120 + i * 24} stroke={ink} />)}
      <text x={420} y={150} style={{ ...txt, fontSize: 15, fill: ink, fontWeight: 700 }}>ml ÷ seconden</text>
      <text x={420} y={172} style={txt}>= snelheid</text>
    </>
  )
  if (kind === 'flush') body = (
    <>
      <Reservoir x={50} color={blue} label="" className="ac-clean-fill" />
      <text className="ac-phase1" x={70} y={16} style={txt}>Reinigingsmiddel</text>
      <text className="ac-phase2" x={70} y={16} style={txt}>Gin</text>
      <path d="M70 96 V150 Q70 170 95 170 H330 Q352 170 352 188" fill="none" stroke={soft} strokeWidth={7} strokeLinecap="round" />
      <path className="ac-flow ac-clean" d="M70 96 V150 Q70 170 95 170 H330 Q352 170 352 188" fill="none" stroke={blue} strokeWidth={4} strokeLinecap="round" />
      <Pump x={200} y={170} />
      <path d="M300 195 L310 235 H395 L405 195" fill="none" stroke={ink} strokeWidth={2.5} />
      <rect className="ac-clean-fill" x={313} y={208} width={79} height={25} fill={blue} opacity={.7} />
      <text className="ac-phase1" x={352} y={256} style={txt}>Blauw: nog niet klaar</text>
      <text className="ac-phase2" x={352} y={256} style={{ ...txt, fill: '#1e7a34', fontWeight: 700 }}>Geen blauw meer ✓</text>
    </>
  )
  if (kind === 'co2') body = (
    <>
      <rect x={40} y={60} width={56} height={150} rx={26} fill={ink} /><text x={68} y={232} style={txt}>CO2</text>
      <Flow d="M96 100 H190" color={soft} />
      <rect x={190} y={70} width={70} height={90} rx={14} fill={teal} /><text x={225} y={185} style={txt}>Mixer onder druk</text>
      <Flow d="M260 115 H390 Q410 115 410 135 V150" color={teal} />
      <rect x={315} y={98} width={34} height={34} rx={6} fill="#fff" stroke={ink} strokeWidth={2.5} />
      <line className="ac-valve" x1={320} x2={344} y1={115} y2={115} stroke={ink} strokeWidth={5} style={{ transformOrigin: '332px 115px' }} />
      <text x={332} y={88} style={txt}>Ventiel</text>
      <Glass x={380} y={155} />
    </>
  )
  if (kind === 'models') {
    const m = MODELS[arg] || MODELS.mate1
    const step = m.cols > 8 ? 20 : 34
    const x0 = 240 - (m.cols * step) / 2
    body = (
      <>
        <rect x={x0 - 20} y={30} width={m.cols * step + 40} height={190} rx={22} fill="#fff" stroke={ink} strokeWidth={2.5} />
        <rect x={190} y={48} width={100} height={52} rx={8} fill={ink} />
        <text x={240} y={80} style={{ ...txt, fill: '#fff', fontWeight: 700 }}>{m.name}</text>
        {Array.from({ length: m.cols * m.rows }, (_, i) => (
          <rect key={i} className="ac-pop" style={{ animationDelay: `${i * .06}s` }} x={x0 + (i % m.cols) * step + 3} y={120 + Math.floor(i / m.cols) * 44}
            width={step - 7} height={34} rx={5} fill={[blue, amber, teal][i % 3]} />
        ))}
        <text x={240} y={245} style={txt}>{m.cols * m.rows} leidingen in beeld{m.co2 ? ' · met CO2 en ventielen' : ''}</text>
      </>
    )
  }
  if (!body) return null
  return <svg viewBox="0 0 480 265" role="img" aria-label={name} style={{ width: '100%', maxWidth: 520, display: 'block', margin: '0 auto' }}>{body}</svg>
}
