// Ilustração da réplica virtual da colmeia (SVG gerado a partir do estado do gêmeo).
// Cores do ninho seguem uma escala divergente: azul (frio) ↔ cinza neutro (34,5 °C) ↔ vermelho (quente).
import { fmtNum } from './charts.js';

const COLD = [0x33, 0x8c, 0xed], MID = [0x6b, 0x63, 0x58], HOT = [0xeb, 0x62, 0x63];
function mix(a, b, t) { return a.map((v, i) => Math.round(v + (b[i] - v) * t)); }
function hex(c) { return '#' + c.map((v) => v.toString(16).padStart(2, '0')).join(''); }
export function broodColor(t) {
  if (t === null || t === undefined || Number.isNaN(t)) return '#3a332a';
  if (t <= 34.5) return hex(mix(MID, COLD, Math.min(1, (34.5 - t) / 3.5)));
  return hex(mix(MID, HOT, Math.min(1, (t - 34.5) / 3.0)));
}

function bees(n, rate) {
  // abelhas saindo/entrando do alvado (animação SMIL ao longo de caminhos curvos)
  let s = '';
  for (let i = 0; i < n; i++) {
    const dir = i % 2 === 0 ? 1 : -1;
    const ex = 200 + dir * (40 + (i * 37) % 120);
    const ey = 260 - (i * 53) % 150;
    const dur = (2.4 + (i % 4) * 0.5) / Math.max(0.6, Math.min(2, rate / 60));
    const path = i % 3 === 2
      ? `M${ex},${ey} Q${(ex + 200) / 2 + dir * 30},${ey + 40} 200,322`   // entrando
      : `M200,322 Q${(ex + 200) / 2 - dir * 30},${330} ${ex},${ey}`;      // saindo
    s += `<g opacity="0.95"><ellipse rx="4.2" ry="2.8" fill="#e3a32b" stroke="#1a1408" stroke-width="1">
      <animateMotion dur="${dur.toFixed(2)}s" repeatCount="indefinite" begin="${(i * 0.37).toFixed(2)}s" path="${path}" rotate="auto"/>
      <animate attributeName="opacity" values="0;1;1;0" dur="${dur.toFixed(2)}s" begin="${(i * 0.37).toFixed(2)}s" repeatCount="indefinite"/></ellipse></g>`;
  }
  return s;
}

export function renderTwin(el, h) {
  const L = (h && h.latest) || {};
  const st = (h && h.analysis && h.analysis.state) || (h && h.state) || {};
  const tb = L.t_brood_c ?? st.t_brood;
  const th = L.t_hive_c;
  const w = L.weight_kg ?? st.weight_kg;
  const reserve = st.reserve_kg;
  const frac = Math.max(0, Math.min(1, (reserve ?? 0) / 30));
  const outPm = L.out_pm ?? 0;
  const inPm = L.in_pm ?? 0;
  const nBees = Math.max(0, Math.min(14, Math.round((outPm + inPm) / 14)));
  const piping = L.piping_ratio ?? 0;
  const rms = L.snd_rms ?? 0.1;
  const fan = !!(h && h.fan);
  const tilt = L.tilt_deg ?? 0;
  const rings = Math.max(1, Math.min(4, Math.round(rms * 14)));
  const pipeColor = piping > 0.3 ? '#e76624' : '#a89f90';
  const honeyTop = 160 - 80 * frac;
  const tiltDeg = Math.min(25, tilt > 8 ? tilt : 0);
  let ringsSvg = '';
  for (let i = 0; i < rings; i++) {
    ringsSvg += `<circle class="sound-ring" cx="336" cy="214" r="${16 + i * 8}" fill="none" stroke="${pipeColor}" stroke-width="1.6" style="animation-delay:${i * 0.45}s"/>`;
  }
  el.innerHTML = `
  <svg class="twin-svg" viewBox="0 0 400 440" role="img" aria-label="Réplica virtual da colmeia">
    <defs>
      <pattern id="hexp" width="14" height="12" patternUnits="userSpaceOnUse">
        <path d="M3.5 0h7l3.5 6-3.5 6h-7L0 6z" fill="none" stroke="rgba(26,20,8,0.35)" stroke-width="1"/>
      </pattern>
      <radialGradient id="broodg" cx="50%" cy="50%" r="60%">
        <stop offset="0%" stop-color="${broodColor(tb)}" stop-opacity="1"/>
        <stop offset="100%" stop-color="${broodColor(tb)}" stop-opacity="0.25"/>
      </radialGradient>
      <linearGradient id="wood" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#5a4630"/><stop offset="1" stop-color="#4a3a28"/></linearGradient>
    </defs>
    <g transform="rotate(${tiltDeg} 200 360)">
      <!-- tampa -->
      <path d="M78 52 L322 52 L332 66 L68 66 Z" fill="#6b5338" stroke="#2a2016" stroke-width="1.5"/>
      <!-- melgueira -->
      <rect x="90" y="66" width="220" height="98" rx="3" fill="url(#wood)" stroke="#2a2016" stroke-width="1.5"/>
      <rect x="98" y="${honeyTop}" width="204" height="${160 - honeyTop}" fill="#e3a32b" opacity="0.92"/>
      <rect x="98" y="${honeyTop}" width="204" height="${160 - honeyTop}" fill="url(#hexp)"/>
      ${[1, 2, 3, 4, 5, 6, 7, 8, 9].map((i) => `<line x1="${98 + i * 20.4}" y1="72" x2="${98 + i * 20.4}" y2="160" stroke="rgba(0,0,0,0.25)" stroke-width="1"/>`).join('')}
      <text x="104" y="84" fill="#f1ebe0" font-size="11" font-weight="600">Melgueira</text>
      <text x="296" y="84" fill="#f1ebe0" font-size="11" text-anchor="end">reserva ${fmtNum(reserve, 1)} kg</text>
      <!-- ninho -->
      <rect x="90" y="166" width="220" height="140" rx="3" fill="url(#wood)" stroke="#2a2016" stroke-width="1.5"/>
      <ellipse cx="200" cy="238" rx="86" ry="52" fill="url(#broodg)"/>
      ${[1, 2, 3, 4, 5, 6, 7, 8, 9].map((i) => `<line x1="${98 + i * 20.4}" y1="172" x2="${98 + i * 20.4}" y2="300" stroke="rgba(0,0,0,0.22)" stroke-width="1"/>`).join('')}
      <text x="104" y="184" fill="#f1ebe0" font-size="11" font-weight="600">Ninho de cria</text>
      <text x="200" y="244" fill="#f1ebe0" font-size="22" font-weight="700" text-anchor="middle">${fmtNum(tb, 1)} °C</text>
      <text x="200" y="262" fill="#f1ebe0" font-size="10.5" text-anchor="middle" opacity="0.85">sonda DS18B20</text>
      <circle cx="200" cy="226" r="3" fill="#f1ebe0"/>
      <!-- alvado -->
      <rect x="160" y="306" width="80" height="10" fill="#1a140c" stroke="#2a2016"/>
      <rect x="162" y="308" width="6" height="6" fill="#e24d8b" opacity="0.9"/><rect x="232" y="308" width="6" height="6" fill="#e24d8b" opacity="0.9"/>
      <!-- base e balança -->
      <rect x="84" y="316" width="232" height="10" fill="#3b2f22" stroke="#2a2016"/>
      <rect x="96" y="326" width="208" height="14" rx="3" fill="#2b2620" stroke="#4a4237"/>
      <rect x="150" y="344" width="100" height="30" rx="6" fill="#120f0b" stroke="#4a4237"/>
      <text x="200" y="365" fill="#7fe08a" font-size="16" font-weight="700" text-anchor="middle" font-family="ui-monospace,Consolas,monospace">${fmtNum(w, 2)} kg</text>
      <text x="200" y="388" fill="#a89f90" font-size="10.5" text-anchor="middle">balança · HX711</text>
      <!-- DHT22 -->
      <rect x="282" y="168" width="22" height="14" rx="2" fill="#e8e4dc" stroke="#2a2016"/>
      <text x="300" y="196" fill="#f1ebe0" font-size="10.5" text-anchor="end">ar ${fmtNum(th, 1)} °C · ${fmtNum(L.rh_hive, 0)}%</text>
      <!-- ventilador -->
      <g transform="translate(66 236)">
        <circle r="17" fill="#1a140c" stroke="${fan ? '#0aac23' : '#4a4237'}" stroke-width="2"/>
        <g class="${fan ? 'fan-spin' : ''}">
          <path d="M0 0 L-3 -13 Q0 -16 3 -13 Z M0 0 L13 -3 Q16 0 13 3 Z M0 0 L3 13 Q0 16 -3 13 Z M0 0 L-13 3 Q-16 0 -13 -3 Z" fill="${fan ? '#7fe08a' : '#7c7467'}"/>
        </g>
        <text y="32" fill="${fan ? '#7fe08a' : '#7c7467'}" font-size="10" text-anchor="middle">${fan ? 'ventilando' : 'ventilador'}</text>
      </g>
    </g>
    <!-- microfone e anéis sonoros -->
    ${ringsSvg}
    <circle cx="336" cy="214" r="9" fill="#1a140c" stroke="#a89f90" stroke-width="1.5"/>
    <rect x="333" y="208" width="6" height="10" rx="3" fill="#a89f90"/>
    <text x="336" y="262" fill="#f1ebe0" font-size="10.5" text-anchor="middle">${fmtNum(L.f_dom_hz, 0)} Hz</text>
    <text x="336" y="276" fill="${piping > 0.3 ? '#e76624' : '#a89f90'}" font-size="10" text-anchor="middle">${piping > 0.3 ? 'piping!' : 'zumbido'}</text>
    <!-- tráfego -->
    ${bees(nBees, outPm + inPm)}
    <text x="200" y="418" fill="#a89f90" font-size="11" text-anchor="middle">alvado · entrada ${fmtNum(inPm, 0)}/min · saída ${fmtNum(outPm, 0)}/min</text>
    ${tiltDeg ? `<text x="200" y="36" fill="#dc3c3d" font-size="12" font-weight="700" text-anchor="middle">⚠ inclinação ${fmtNum(tilt, 0)}°</text>` : ''}
  </svg>`;
}
