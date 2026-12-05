// Painel do Gêmeo Digital de um Apiário — lógica principal (sem build: módulos ES nativos)
import { C, fmtTs, fmtNum, lineChart, heatmap, groupedBars, stripPlot, resizeAll } from './charts.js';
import { renderTwin } from './twin-svg.js';
import { architectureHTML } from './architecture.js';

// ----------------------------------------------------------------- utilidades
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}
const KIND = {
  swarm: 'Enxameação', heat: 'Estresse térmico', food: 'Estresse alimentar', queen: 'Orfandade',
  swarm_now: 'Saída de enxame', heat_now: 'Superaquecimento', tilt: 'Inclinação', harvest: 'Colheita',
  offline: 'Nó offline', sensor_fault: 'Falha de sensor',
};
const RISK_KINDS = ['swarm', 'heat', 'food', 'queen'];
const RISK_COLORS = { swarm: C.s1, heat: C.s2, food: C.s3, queen: C.s4 };
const ACTIONS = {
  swarm: 'Inspecionar realeiras; dar espaço (melgueira) ou dividir a colônia para evitar a perda do enxame.',
  heat: 'Sombrear e ventilar; garantir água próxima ao apiário.',
  food: 'Alimentar (xarope 1:1 ou pasta proteica) e reduzir o alvado contra pilhagem.',
  queen: 'Priorizar inspeção: procurar ovos/cria nova; introduzir rainha ou quadro com cria.',
};
const LEVEL = { normal: ['✓', 'Normal'], atencao: ['!', 'Atenção'], alerta: ['▲', 'Alerta'], critico: ['⬢', 'Crítico'] };
const SEV = { media: ['!', 'Média'], alta: ['▲', 'Alta'], critica: ['⬢', 'Crítica'], info: ['i', 'Info'] };
const SYNC = { sincronizado: ['ok', 'sincronizado'], atrasado: ['warn', 'atrasado'], offline: ['bad', 'offline'], 'sem dados': ['', 'sem dados'] };
const chip = (cls, [icon, label]) => `<span class="status ${cls}"><span aria-hidden="true">${icon}</span>${label}</span>`;
const levelChip = (lvl) => chip(lvl || 'normal', LEVEL[lvl] || LEVEL.normal);
const sevChip = (s) => chip(s, SEV[s] || ['!', s]);

function toast(html, cls = '') {
  const t = document.createElement('div');
  t.className = `toast ${cls}`;
  t.innerHTML = html;
  $('#toasts').appendChild(t);
  setTimeout(() => t.remove(), 7000);
}

// ----------------------------------------------------------------- estado
const S = {
  view: 'apiario', apiary: null, hive: null, snap: null, hist: null, rangeH: 72, alerts: [], alertFilter: 'active',
  validation: null, lab: { timeline: [] }, lastHist: 0, wsOk: false,
};

// ----------------------------------------------------------------- WebSocket
function connectWS() {
  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`);
  ws.onopen = () => { S.wsOk = true; $('#ws-dot').className = 'dot ok'; };
  ws.onclose = () => { S.wsOk = false; $('#ws-dot').className = 'dot bad'; setTimeout(connectWS, 2000); };
  ws.onmessage = (m) => {
    const ev = JSON.parse(m.data);
    switch (ev.type) {
      case 'analysis':
        if (ev.hive === S.hive && S.view === 'colmeia') scheduleHive();
        break;
      case 'reading':
        if (ev.hive === S.hive && S.snap) { S.snap.latest = ev.data; if (S.view === 'colmeia') renderTwin($('#twin-svg'), S.snap); }
        break;
      case 'alert_open': {
        const a = ev.alert;
        toast(`<b>${esc(a.hive)}</b> · ${esc(a.title)}<div class="muted" style="margin-top:3px">${esc(a.detail || '')}</div>`, a.severity);
        refreshAlerts();
        break;
      }
      case 'alert_close': refreshAlerts(); break;
      case 'ack':
        if (ev.timeout) toast(`Comando <b>${esc(ev.cmd)}</b> para ${esc(ev.hive)} sem confirmação (timeout)`, 'alta');
        if (ev.hive === S.hive) scheduleHive();
        break;
      case 'lab_event':
        S.lab.timeline.unshift(ev);
        if (ev.event === 'swarm_takeoff') toast(`🐝 <b>${esc(ev.hive)}</b>: o enxame saiu (evento real no simulador)`, 'critica');
        if (S.view === 'lab') renderLab();
        break;
      case 'reset': location.reload(); break;
      default: break;
    }
  };
  setInterval(() => { if (ws.readyState === 1) ws.send('ping'); }, 20000);
}

// ----------------------------------------------------------------- roteamento
function route() {
  const [, view, arg] = (location.hash || '#/apiario').split('/');
  S.view = view || 'apiario';
  if (S.view === 'colmeia' && arg) {
    S.hive = decodeURIComponent(arg);
    if ([...$('#hive-select').options].some((o) => o.value === S.hive)) $('#hive-select').value = S.hive;
  }
  $$('.view').forEach((v) => v.classList.toggle('active', v.id === `view-${S.view}`));
  $$('#tabs a').forEach((a) => a.classList.toggle('active', a.dataset.view === S.view));
  if (S.view === 'colmeia') { S.lastHist = 0; refreshHive(true); }
  if (S.view === 'alertas') refreshAlerts();
  if (S.view === 'lab') refreshLab();
  if (S.view === 'validacao') renderValidation();
  if (S.view === 'arquitetura') $('#architecture').innerHTML = architectureHTML();
  setTimeout(resizeAll, 30);
}
window.addEventListener('hashchange', route);

// ----------------------------------------------------------------- topo + apiário
async function refreshApiary() {
  try { S.apiary = await api('/api/apiary'); } catch { return; }
  const a = S.apiary;
  $('#apiary-name').textContent = `${a.apiary} · ${a.hives.length} colmeias`;
  const ck = a.clock;
  $('#clock-mode').textContent = ck.mode === 'sim' ? (ck.paused ? 'SIM ⏸' : 'SIM') : 'REAL';
  $('#clock').textContent = fmtTs(ck.ts);
  $('#clock-speed').textContent = ck.mode === 'sim' ? `${fmtNum(ck.speed, 0)}×` : '';
  $('#mqtt-dot').className = `dot ${a.mqtt.connected ? 'ok' : 'bad'}`;
  const w = a.weather || {};
  $('#weather-pill').innerHTML = w.t_amb !== undefined
    ? `${(w.rain_mmph || 0) > 0.2 ? '🌧' : (w.solar || 0) > 0.2 ? '☀' : '☾'} <b>${fmtNum(w.t_amb, 1)} °C</b> ${fmtNum(w.rh_amb, 0)}%`
    : 'clima —';
  // seletores de colmeia
  const names = a.hives.map((h) => h.hive);
  for (const sel of ['#hive-select', '#inj-hive', '#alert-hive']) {
    const el = $(sel);
    const cur = el.value;
    const keepFirst = sel === '#alert-hive' ? '<option value="">Todas as colmeias</option>' : '';
    const opts = keepFirst + names.map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join('');
    if (el.dataset.sig !== opts) { el.innerHTML = opts; el.dataset.sig = opts; if (cur) el.value = cur; }
  }
  if (!S.hive && names.length) S.hive = names[0];
  if (S.hive) $('#hive-select').value = S.hive;
  if (S.view === 'apiario') renderApiary();
}

function renderApiary() {
  const a = S.apiary;
  if (!a) return;
  const hs = a.hives;
  const synced = hs.filter((h) => h.sync === 'sincronizado').length;
  const act = hs.reduce((n, h) => n + h.alerts_open, 0);
  const wsum = hs.reduce((n, h) => n + (h.latest.weight_kg || 0), 0);
  const fcMax = a.forecast && a.forecast.length ? Math.max(...a.forecast.map((f) => f[1])) : null;
  $('#kpis').innerHTML = `
    <div class="card kpi"><div class="label">Nós sincronizados</div><div class="value num">${synced}<small>/ ${hs.length}</small></div>
      <div class="foot">${fmtNum(a.stats.msgs, 0)} mensagens MQTT recebidas</div></div>
    <div class="card kpi"><div class="label">Alertas ativos</div><div class="value num">${act}</div>
      <div class="foot">${hs.filter((h) => h.level !== 'normal').length} colmeia(s) fora do normal</div></div>
    <div class="card kpi"><div class="label">Peso total do apiário</div><div class="value num">${fmtNum(wsum, 0)}<small>kg</small></div>
      <div class="foot">reserva média ${fmtNum(avg(hs.map((h) => h.state.reserve_kg)), 1)} kg/colmeia</div></div>
    <div class="card kpi"><div class="label">Clima</div><div class="value num">${fmtNum(a.weather.t_amb, 1)}<small>°C</small></div>
      <div class="foot">máxima prevista em 48 h: <b>${fmtNum(fcMax, 1)} °C</b></div></div>`;
  $('#comb').innerHTML = hs.map(hiveCard).join('') || '<div class="empty">Nenhuma colmeia publicou dados ainda. Inicie o simulador ou o ESP32 (Wokwi).</div>';
  $$('#comb .hex').forEach((el) => el.addEventListener('click', () => { location.hash = `#/colmeia/${encodeURIComponent(el.dataset.h)}`; }));
  if (a.forecast) {
    lineChart('ch-forecast', [{ name: 'Temperatura prevista', color: C.s3, data: a.forecast.map((f) => [f[0] * 1000, f[1]]) }],
      { unit: '°C', digits: 1, marks: [{ y: 35, label: '35 °C' }] });
  }
  const top = hs.flatMap((h) => []);
  void top;
  renderAlertList($('#apiary-alerts'), S.alerts.filter((x) => !x.closed_at).slice(0, 6));
}
const avg = (xs) => { const v = xs.filter((x) => x !== null && x !== undefined); return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null; };

function hiveCard(h) {
  const r = h.risks || {};
  const th = (S.apiary.model && S.apiary.model.thresholds) || {};
  const [dotc, synclabel] = SYNC[h.sync] || ['', h.sync];
  return `<div class="hex" data-h="${esc(h.hive)}" tabindex="0">
    <div class="hex-badge">${h.sync === 'offline' ? chip('offline', ['○', 'Offline']) : levelChip(h.level)}</div>
    <div class="hx-top"><span class="dot ${dotc}" title="${synclabel}"></span><span class="hx-name">${esc(h.label || h.hive)}</span>
      <span class="hx-src">${esc(h.src || '')}</span></div>
    <div class="hx-vals">
      <div>Peso<b>${fmtNum(h.latest.weight_kg, 1)} kg</b></div>
      <div>Ninho<b>${fmtNum(h.latest.t_brood_c, 1)} °C</b></div>
      <div>Reserva<b>${fmtNum(h.state.reserve_kg, 1)} kg</b></div>
      <div>Tráfego<b>${fmtNum(h.latest.out_pm, 0)}/min</b></div>
    </div>
    ${RISK_KINDS.map((k) => `<div class="hx-bar"><span>${KIND[k]}</span><span class="bar"><i style="width:${Math.round((r[k] || 0) * 100)}%;background:${riskColor(r[k] || 0, th[k] || 0.5)}"></i><s style="left:${Math.round((th[k] || 0.5) * 100)}%"></s></span><span class="num" style="text-align:right">${Math.round((r[k] || 0) * 100)}%</span></div>`).join('')}
  </div>`;
}
function riskColor(v, thr) {
  if (v >= Math.max(0.85, thr)) return C.critical;
  if (v >= thr) return C.serious;
  if (v >= thr * 0.6) return C.warning;
  return C.good;
}
function riskLevel(v, thr) {
  if (v >= Math.max(0.85, thr)) return 'critico';
  if (v >= thr) return 'alerta';
  if (v >= thr * 0.6) return 'atencao';
  return 'normal';
}

// ----------------------------------------------------------------- colmeia
let hiveTimer = null;
function scheduleHive() { if (!hiveTimer) hiveTimer = setTimeout(() => { hiveTimer = null; refreshHive(); }, 400); }

async function refreshHive(force = false) {
  if (!S.hive) return;
  try { S.snap = await api(`/api/hives/${encodeURIComponent(S.hive)}`); } catch { return; }
  renderHive();
  if (force || Date.now() - S.lastHist > 4000) {
    S.lastHist = Date.now();
    try { S.hist = await api(`/api/hives/${encodeURIComponent(S.hive)}/history?hours=${S.rangeH}`); } catch { return; }
    renderHiveCharts();
  }
}

function renderHive() {
  const h = S.snap;
  if (!h) return;
  const a = h.analysis || {};
  const st = a.state || {};
  const L = h.latest || {};
  $('#hive-status').innerHTML = levelChip(h.level);
  const [dotc, synclabel] = SYNC[h.sync] || ['', h.sync];
  $('#hive-sync').innerHTML = `<span class="dot ${dotc}"></span>${synclabel} · ${fmtTs(h.ts)}${h.latency_s !== null && h.latency_s !== undefined ? ` · latência ${fmtNum(h.latency_s, 2)} s` : ''}`;
  $('#hive-src').innerHTML = `origem: <b>${esc(h.src || '—')}</b> · ${fmtNum(h.msgs, 0)} msgs · ${h.lost} perdidas`;
  $('#export-csv').href = `/api/hives/${encodeURIComponent(h.hive)}/export.csv`;
  $('#state-sub').textContent = `Histórico sincronizado: ${fmtNum(a.history_h, 0)} h · análise em ${fmtTs(a.ts)}`;
  renderTwin($('#twin-svg'), h);
  const d24 = st.weight_d24;
  const tile = (label, value, unit, foot = '') => `<div class="tile"><div class="label">${label}</div><div class="value">${value}<small> ${unit}</small></div><div class="foot">${foot}</div></div>`;
  const deltaTxt = (v, u, d = 2) => (v === null || v === undefined ? '—' : `<span class="${v >= 0 ? 'delta-up' : 'delta-down'}">${v >= 0 ? '▲' : '▼'} ${fmtNum(Math.abs(v), d)} ${u}</span>`);
  $('#tiles').innerHTML = [
    tile('Peso', fmtNum(L.weight_kg ?? st.weight_kg, 2), 'kg', `24 h: ${deltaTxt(d24, 'kg')}`),
    tile('Reserva de mel (est.)', fmtNum(st.reserve_kg, 1), 'kg', st.days_to_critical !== null && st.days_to_critical < 30
      ? `<span class="delta-down">crítica em ~${fmtNum(st.days_to_critical, 1)} d</span>` : `tendência ${deltaTxt(st.reserve_slope3d, 'kg/d')}`),
    tile('Ninho de cria', fmtNum(L.t_brood_c ?? st.t_brood, 2), '°C', `estabilidade ${fmtNum(st.thermal_stability_pct, 0)}% · cria ${st.brood || '—'}`),
    tile('Ar interno', `${fmtNum(L.t_hive_c, 1)}`, `°C · ${fmtNum(L.rh_hive, 0)}% UR`, 'DHT22 sob a tampa'),
    tile('Zumbido', fmtNum(L.f_dom_hz, 0), 'Hz', `piping ${fmtNum(L.piping_ratio, 2)} · ${fmtNum(st.piping_bursts24, 0)} rajadas/24 h`),
    tile('Tráfego no alvado', `${fmtNum(L.in_pm, 0)} / ${fmtNum(L.out_pm, 0)}`, 'entra/sai por min', `saídas em 24 h: ${fmtNum(st.departures24, 0)}`),
    tile('Força da colônia', st.strength_class || '—', st.adults_est ? `~${fmtNum(st.adults_est / 1000, 0)} mil adultas` : '', `sombreamento est. ${fmtNum(st.shade_est, 1)}`),
    tile('Fidelidade do gêmeo', fmtNum(st.tb_model_mae24, 2), '°C (MAE 24 h)', `física esperava ${fmtNum(st.tb_expected, 2)} °C`),
    tile('Vibração / inclinação', `${fmtNum(L.vib_rms_mg, 0)}`, `mg · ${fmtNum(L.tilt_deg, 1)}°`, 'MPU6050'),
    tile('Rede', `${fmtNum(L.rssi, 0)}`, 'dBm', `${h.faults && h.faults.length ? `<span class="delta-down">falha: ${esc(h.faults.join(', '))}</span>` : 'sensores OK'}`),
  ].join('');
  // riscos
  const risks = a.risks || {};
  const thr = a.thresholds || {};
  const openByKind = Object.fromEntries((h.alerts || []).map((x) => [x.kind, x]));
  $('#risks').innerHTML = RISK_KINDS.map((k) => {
    const v = risks[k] || 0;
    const t = thr[k] || 0.5;
    const lvl = riskLevel(v, t);
    const ex = (a.explain || {})[k] || [];
    const al = openByKind[k];
    return `<div class="risk-row">
      <div><div class="rname">${KIND[k]}</div><div class="rsub">${esc((a.fusion || {})[k] || '')} · ML ${fmtNum(((a.risk_ml || {})[k] || 0) * 100, 0)}% · regras ${fmtNum(((a.risk_rules || {})[k] || 0) * 100, 0)}%</div></div>
      <div><span class="bar"><i style="width:${Math.round(v * 100)}%;background:${riskColor(v, t)}"></i><s style="left:${Math.round(t * 100)}%"></s></span></div>
      <div class="rval">${Math.round(v * 100)}%</div>
    </div>
    ${v >= 0.25 || al ? `<div class="explain">${levelChip(lvl)} ${al ? `<b style="margin-left:6px">${esc(al.detail || '')}</b>` : ''}
      ${ex.length ? `<ul>${ex.map((e) => `<li>${esc(e)}</li>`).join('')}</ul>` : ''}
      <div class="act"><b>Ação sugerida:</b> ${ACTIONS[k]}</div></div>` : ''}`;
  }).join('') + (h.alerts || []).filter((x) => !RISK_KINDS.includes(x.kind)).map((x) => `<div class="explain">${sevChip(x.severity)} <b>${esc(x.title)}</b> — ${esc(x.detail)}<div class="act"><b>Ação:</b> ${esc(x.action)}</div></div>`).join('');
  // comandos
  const fanBtn = $('#btn-fan');
  fanBtn.classList.toggle('on', !!h.fan);
  fanBtn.textContent = h.fan ? 'Ventilação: LIGADA' : 'Ventilação: desligada';
  $('#auto-fan').checked = !!(h.config && h.config.auto_fan);
  if (document.activeElement !== $('#tare-cfg')) $('#tare-cfg').value = (h.config && h.config.tare_kg) ?? '';
  $('#cmd-log').innerHTML = (h.commands || []).slice(0, 6).map((c) => `<div class="row" style="gap:8px; padding:3px 0">
      <span class="faint num">${fmtTs(c.sent_at)}</span><span class="mono">${esc(JSON.stringify(c.cmd))}</span>
      <span class="faint">${esc(c.origin || '')}</span>
      <span style="margin-left:auto">${c.ok === true ? '<span class="pass">✓ ACK</span>' : c.ok === false ? '<span class="fail">✗ falhou</span>' : '<span class="faint">⏳ aguardando</span>'}</span></div>`).join('')
    || '<span class="faint">Nenhum comando enviado.</span>';
  // verdade de campo (laboratório)
  const tr = h.truth;
  $('#truth-card').classList.toggle('hidden', !tr);
  if (tr) {
    const row = (k, real, est) => `<tr><td>${k}</td><td class="num"><b>${real}</b></td><td class="num">${est}</td></tr>`;
    $('#truth').innerHTML = `<table class="tbl"><tr><th>Grandeza</th><th>Verdade (simulador)</th><th>Gêmeo (estimado)</th></tr>
      ${row('Reserva (mel + néctar)', `${fmtNum(tr.stores_kg, 1)} kg`, `${fmtNum(st.reserve_kg, 1)} kg`)}
      ${row('Abelhas adultas', `${fmtNum(tr.adults / 1000, 1)} mil`, st.adults_est ? `${fmtNum(st.adults_est / 1000, 1)} mil` : '—')}
      ${row('Cria', `${fmtNum(tr.brood / 1000, 1)} mil células`, st.brood || '—')}
      ${row('Temperatura do ninho', `${fmtNum(tr.t_brood, 2)} °C`, `${fmtNum(L.t_brood_c, 2)} °C (sensor)`)}
      ${row('Pré-enxameação (oculto)', tr.pre_swarm ? '<span class="fail">SIM</span>' : 'não', `risco ${Math.round((risks.swarm || 0) * 100)}%`)}
      ${row('Orfandade (oculto)', tr.queenless ? '<span class="fail">SIM</span>' : 'não', `risco ${Math.round((risks.queen || 0) * 100)}%`)}
      ${row('Néctar disponível', fmtNum(tr.nectar, 2), '—')}
    </table>`;
  }
  $('#log-list').innerHTML = (h.log || []).length ? `<table class="tbl"><tr><th>Quando</th><th>Tipo</th><th>Detalhes</th></tr>${(h.log || []).slice(0, 8).map((l) => `<tr><td class="num">${fmtTs(l.ts)}</td><td>${esc(l.kind)}</td><td class="muted">${esc([
    l.queen_seen === true ? 'rainha vista' : l.queen_seen === false ? 'rainha NÃO vista' : '', l.brood_frames ? `${l.brood_frames} quadros de cria` : '',
    l.queen_cells ? 'realeiras presentes' : '', l.kg ? `${l.kg} kg` : '', l.notes || ''].filter(Boolean).join(' · '))}</td></tr>`).join('')}</table>` : '<span class="faint">Sem registros.</span>';
}

function renderHiveCharts() {
  const H = S.hist;
  const a = (S.snap && S.snap.analysis) || {};
  if (!H || !H.ts) return;
  const ms = H.ts.map((t) => t * 1000);
  const ser = (col) => ms.map((t, i) => [t, H[col] ? H[col][i] : null]);
  const logs = ((S.snap && S.snap.log) || []).filter((l) => l.ts * 1000 >= ms[0]);
  const logAreas = logs.map((l) => ({ from: l.ts * 1000 - 15 * 60e3, to: l.ts * 1000 + 45 * 60e3, label: { inspection: 'insp.', harvest: 'colheita', feeding: 'alim.' }[l.kind] || l.kind }));
  lineChart('ch-weight', [{ name: 'Peso', color: C.s1, data: ser('weight_kg') }], { unit: 'kg', digits: 2, markAreas: logAreas });
  const amb = H.weather ? H.weather.ts.map((t, i) => [t * 1000, H.weather.t_amb[i]]) : [];
  const model = H.model ? H.model.ts.map((t, i) => [t * 1000, H.model.tb_expected[i]]) : [];
  lineChart('ch-temp', [
    { name: 'Ninho (sensor)', color: C.s1, data: ser('t_brood_c') },
    { name: 'Ar interno', color: C.s2, data: ser('t_hive_c') },
    { name: 'Ambiente', color: C.s3, data: amb },
    { name: 'Ninho (modelo físico)', color: C.s4, data: model, dashed: true },
  ], { unit: '°C', digits: 2, bands: [{ from: 33.5, to: 35.5, label: 'faixa ideal' }], marks: [{ y: 36, label: '36 °C estresse', color: C.critical }] });
  const pj = (a.projection && a.projection.t_brood) || [];
  lineChart('ch-proj', [
    { name: 'Ninho projetado', color: C.s1, data: pj.map((p) => [p[0] * 1000, p[1]]) },
    { name: 'Ambiente previsto', color: C.s3, data: pj.map((p) => [p[0] * 1000, p[2]]) },
  ], { unit: '°C', digits: 1, marks: [{ y: 36, label: '36 °C', color: C.critical }] });
  const rp = (a.projection && a.projection.reserve) || [];
  const rh = H.model ? H.model.ts.map((t, i) => [t * 1000, H.model.reserve_kg[i]]) : [];
  lineChart('ch-reserve', [
    { name: 'Estimada (histórico)', color: C.s1, data: rh },
    { name: 'Projeção (tendência)', color: C.s4, data: rp.map((p) => [p[0] * 1000, p[1]]), dashed: true },
  ], { unit: 'kg', digits: 1, yMin: 0, marks: [{ y: (a.projection && a.projection.critical_kg) || 3, label: 'nível crítico', color: C.critical }] });
  const bands = ['band_100_200', 'band_200_300', 'band_300_400', 'band_400_500', 'band_500_600'];
  const step = Math.max(1, Math.ceil(H.ts.length / 110));  // <= ~110 colunas: células com largura legível
  const idx = H.ts.map((_, i) => i).filter((i) => i % step === 0);
  heatmap('ch-spec', idx.map((i) => H.ts[i]), bands.map((b) => idx.map((i) => (H[b] ? H[b][i] : null))),
    ['100–200 Hz', '200–300 Hz', '300–400 Hz', '400–500 Hz', '500–600 Hz']);
  lineChart('ch-piping', [{ name: 'Razão de piping', color: C.s2, data: ser('piping_ratio') }], { unit: '', digits: 3, yMin: 0, marks: [{ y: 0.3, label: 'rajada' }] });
  lineChart('ch-traffic', [{ name: 'Entradas', color: C.s1, data: ser('in_pm') }, { name: 'Saídas', color: C.s2, data: ser('out_pm') }], { unit: '/min', digits: 0, yMin: 0 });
  lineChart('ch-rh', [{ name: 'Umidade interna', color: C.s3, data: ser('rh_hive') }], { unit: '%', digits: 1 });
  const rk = H.risk || { ts: [] };
  lineChart('ch-risk', RISK_KINDS.map((k) => ({ name: KIND[k], color: RISK_COLORS[k], data: rk.ts.map((t, i) => [t * 1000, rk[k][i]]) })),
    { unit: '', digits: 2, yMin: 0, yMax: 1 });
}

// eventos da visão colmeia
$('#hive-select').addEventListener('change', (e) => { location.hash = `#/colmeia/${encodeURIComponent(e.target.value)}`; });
$$('#range-seg button').forEach((b) => b.addEventListener('click', () => {
  $$('#range-seg button').forEach((x) => x.classList.toggle('active', x === b));
  S.rangeH = +b.dataset.h; S.lastHist = 0; refreshHive(true);
}));
async function sendCmd(body) {
  try { await api(`/api/hives/${encodeURIComponent(S.hive)}/command`, { method: 'POST', body }); toast(`Comando <b>${esc(body.cmd)}</b> enviado para ${esc(S.hive)} via MQTT`); refreshHive(); }
  catch (e) { toast(`Falha ao enviar: ${esc(e.message)}`, 'alta'); }
}
$('#btn-fan').addEventListener('click', () => sendCmd({ cmd: 'fan', on: !(S.snap && S.snap.fan) }));
$('#btn-tare').addEventListener('click', () => { if (confirm('Zerar a balança desta colmeia? (use com a caixa vazia)')) sendCmd({ cmd: 'tare' }); });
$('#btn-identify').addEventListener('click', () => sendCmd({ cmd: 'identify' }));
$('#auto-fan').addEventListener('change', async (e) => { await api(`/api/hives/${encodeURIComponent(S.hive)}/config`, { method: 'PUT', body: { auto_fan: e.target.checked } }); refreshHive(); });
$('#btn-save-cfg').addEventListener('click', async () => {
  const v = parseFloat($('#tare-cfg').value);
  if (Number.isFinite(v)) { await api(`/api/hives/${encodeURIComponent(S.hive)}/config`, { method: 'PUT', body: { tare_kg: v } }); toast('Configuração salva'); refreshHive(true); }
});
$('#btn-log').addEventListener('click', async () => {
  const num = (id) => { const v = parseFloat($(id).value); return Number.isFinite(v) ? v : null; };
  const bool = (id) => ($(id).value === '' ? null : $(id).value === '1');
  const body = { kind: $('#log-kind').value, queen_seen: bool('#log-queen'), brood_frames: num('#log-brood'), queen_cells: bool('#log-cells'),
    kg: num('#log-kg'), notes: $('#log-notes').value || null, apply_to_sim: $('#log-apply').checked };
  await api(`/api/hives/${encodeURIComponent(S.hive)}/log`, { method: 'POST', body });
  $('#log-notes').value = '';
  toast('Registro do apicultor salvo');
  refreshHive(true);
});

// ----------------------------------------------------------------- alertas
async function refreshAlerts() {
  try { S.alerts = await api('/api/alerts?limit=300'); } catch { return; }
  const active = S.alerts.filter((a) => !a.closed_at);
  $('#tab-alert-count').textContent = active.length ? `(${active.length})` : '';
  if (S.view === 'alertas') renderAlertsTable();
  if (S.view === 'apiario') renderAlertList($('#apiary-alerts'), active.slice(0, 6));
}
function renderAlertList(el, list) {
  el.innerHTML = list.length ? list.map((a) => `<div class="alert-item">${sevChip(a.severity)}
      <div><div class="at"><a href="#/colmeia/${encodeURIComponent(a.hive)}">${esc(a.hive)}</a> · ${esc(a.title)}</div>
      <div class="ad">${esc(a.detail || '')}</div></div><div class="when">${fmtTs(a.opened_at)}</div></div>`).join('')
    : `<div class="empty">${chip('normal', ['✓', 'Nenhum alerta ativo'])}</div>`;
}
function renderAlertsTable() {
  const hv = $('#alert-hive').value;
  const list = S.alerts.filter((a) => (S.alertFilter === 'all' || !a.closed_at) && (!hv || a.hive === hv));
  $('#alerts-table').innerHTML = list.length ? `<table class="tbl"><tr><th>Severidade</th><th>Colmeia</th><th>Alerta</th><th>Risco</th><th>Aberto</th><th>Fechado</th><th></th></tr>
    ${list.map((a) => `<tr><td>${sevChip(a.severity)}</td><td><a href="#/colmeia/${encodeURIComponent(a.hive)}">${esc(a.hive)}</a></td>
      <td><b>${esc(a.title)}</b><div class="muted" style="font-size:12.5px">${esc(a.detail || '')}</div>
        ${(a.explain || []).length ? `<ul class="muted" style="font-size:12px;margin:4px 0 0 16px;padding:0">${a.explain.map((e) => `<li>${esc(e)}</li>`).join('')}</ul>` : ''}
        <div style="font-size:12.5px;margin-top:4px"><b>Ação:</b> ${esc(a.action || '')}</div></td>
      <td class="num">${a.risk !== null && a.risk !== undefined ? `${Math.round(a.risk * 100)}%` : '—'}</td>
      <td class="num">${fmtTs(a.opened_at)}</td><td class="num">${a.closed_at ? fmtTs(a.closed_at) : '<span class="faint">ativo</span>'}</td>
      <td>${a.ack ? '<span class="faint">✓ ciente</span>' : `<button class="btn sm" data-ack="${a.id}">Ciente</button>`}</td></tr>`).join('')}</table>`
    : '<div class="empty">Nenhum alerta para o filtro escolhido.</div>';
  $$('#alerts-table [data-ack]').forEach((b) => b.addEventListener('click', async () => { await api(`/api/alerts/${b.dataset.ack}/ack`, { method: 'POST' }); refreshAlerts(); }));
}
$$('#alert-filter button').forEach((b) => b.addEventListener('click', () => {
  $$('#alert-filter button').forEach((x) => x.classList.toggle('active', x === b));
  S.alertFilter = b.dataset.f; renderAlertsTable();
}));
$('#alert-hive').addEventListener('change', renderAlertsTable);

// ----------------------------------------------------------------- laboratório
async function refreshLab() {
  try { const d = await api('/api/lab/truth'); S.lab.timeline = d.timeline || []; } catch { /* sem mundo simulado */ }
  await refreshAlerts();
  renderLab();
}
function renderLab() {
  const ck = (S.apiary && S.apiary.clock) || {};
  $$('#speed-seg button').forEach((b) => b.classList.toggle('active', +b.dataset.v === Math.round(ck.speed || 0)));
  $('#btn-pause').textContent = ck.paused ? 'Retomar' : 'Pausar';
  const items = [];
  const EV = { swarm: 'Enxameação injetada', heat_wave: 'Onda de calor injetada', dearth: 'Escassez de néctar', queen_loss: 'Perda da rainha',
    harvest: 'Colheita', feeding: 'Alimentação', inspection: 'Inspeção', swarm_takeoff: '🐝 Saída do enxame (real)', heat_stress_onset: '🌡 Ninho > 36 °C (real)' };
  for (const e of S.lab.timeline) {
    let extra = '';
    if (e.event === 'swarm' && e.end) extra = `pré-enxameação até ${fmtTs(e.end)}`;
    if (e.event === 'heat_wave') extra = `${fmtTs(e.start)} → ${fmtTs(e.end)} (+${fmtNum(e.params && e.params.intensity, 1)} °C)`;
    if (e.event === 'swarm_takeoff' || e.event === 'heat_stress_onset') {
      const kind = e.event === 'swarm_takeoff' ? 'swarm' : 'heat';
      const al = S.alerts.filter((a) => a.hive === e.hive && a.kind === kind && a.opened_at <= e.start && a.opened_at >= e.start - 10 * 86400)
        .sort((x, y) => x.opened_at - y.opened_at)[0];
      extra = al ? `<span class="pass">✓ alerta do gêmeo ${fmtNum((e.start - al.opened_at) / 3600, 1)} h antes</span> (aberto ${fmtTs(al.opened_at)})`
        : '<span class="fail">✗ sem alerta prévio do gêmeo</span>';
    }
    items.push({ ts: e.ts, html: `<b>${EV[e.event] || esc(e.event)}</b>${e.hive ? ` · ${esc(e.hive)}` : ' · apiário'}${e.scheduled ? ' <span class="faint">(cenário)</span>' : ''}<div class="muted" style="font-size:12px">${extra}</div>` });
  }
  for (const a of S.alerts.filter((x) => RISK_KINDS.includes(x.kind) || x.kind === 'swarm_now')) {
    items.push({ ts: a.opened_at, html: `${sevChip(a.severity)} <b>Gêmeo: ${esc(a.title)}</b> · ${esc(a.hive)}<div class="muted" style="font-size:12px">${esc(a.detail || '')}</div>` });
  }
  items.sort((x, y) => y.ts - x.ts);
  $('#lab-timeline').innerHTML = items.length ? items.map((i) => `<div class="timeline-item"><div class="tt">${fmtTs(i.ts)}</div><div>${i.html}</div></div>`).join('')
    : '<div class="empty">Sem eventos ainda. Injete um evento ao lado.</div>';
}
$$('#speed-seg button').forEach((b) => b.addEventListener('click', async () => { await api(`/api/lab/speed?value=${b.dataset.v}`, { method: 'POST' }); toast(`Velocidade: ${b.dataset.v}×`); }));
$('#btn-pause').addEventListener('click', async () => { const p = !(S.apiary && S.apiary.clock.paused); await api(`/api/lab/pause?paused=${p}`, { method: 'POST' }); });
$('#btn-inject').addEventListener('click', async () => {
  const ev = $('#inj-event').value;
  const body = { event: ev, hive: $('#inj-hive').value, in_hours: parseFloat($('#inj-in').value) || 0,
    days: parseFloat($('#inj-days').value) || null, intensity: parseFloat($('#inj-int').value) || null };
  if (ev === 'heat_wave' && !body.in_hours) delete body.in_hours;
  try { await api('/api/lab/inject', { method: 'POST', body }); toast(`Evento <b>${esc(ev)}</b> injetado no mundo simulado`); setTimeout(refreshLab, 800); }
  catch (e) { toast(`Falha: ${esc(e.message)}`, 'alta'); }
});

// ----------------------------------------------------------------- validação
const pct = (v) => (v === null || v === undefined ? '—' : `${fmtNum(v * 100, 0)}%`);
function cvCard(cv, ks) {
  const rows = ks.map((k) => {
    const r = cv.kinds[k] || {};
    const ok = (r.tpr_24h || 0) >= 0.8;
    return `<tr><td>${KIND[k]}</td><td class="num">${r.n_events ?? '—'}</td>
      <td class="num">${pct(r.tpr_24h)} ${r.n_events ? chip(ok ? 'normal' : 'critico', [ok ? '✓' : '✗', ok ? 'atende' : 'abaixo']) : ''}</td>
      <td class="num">${pct(r.tpr_0h)}</td><td class="num">${fmtNum(r.median_lead_h, 0)} h</td>
      <td class="num">${fmtNum(r.fa_per_hive_week, 3)}</td></tr>`;
  }).join('');
  return `<div class="card" style="margin-top:14px"><h3>Validação cruzada agrupada por apiário (${cv.folds} dobras)</h3>
    <div class="sub">Segunda evidência, no conjunto de treino: cada apiário é previsto por um modelo que nunca o viu (out-of-fold).
      Foi sobre essas predições que a fusão e o limiar de cada risco foram escolhidos.</div>
    <table class="tbl"><thead><tr><th>Risco</th><th>Eventos</th><th>TPR@24h</th><th>TPR@0h</th><th>Antecedência mediana</th>
      <th>Falsos alarmes / colmeia·semana</th></tr></thead><tbody>${rows}</tbody></table></div>`;
}

async function renderValidation() {
  const el = $('#validation');
  if (!S.validation) {
    try { S.validation = await api('/api/validation'); } catch {
      el.innerHTML = '<div class="card empty">Validação ainda não gerada. Rode <span class="mono">python -m models.evaluate</span>.</div>'; return;
    }
  }
  const v = S.validation;
  const R = v.results.hybrid;
  const ks = ['swarm', 'heat', 'food'];
  const card = (k) => {
    const r = R[k];
    const ok = (r.tpr_24h || 0) >= v.criterion.tpr_min;
    return `<div class="card kpi"><div class="label">${KIND[k]} · ${r.n_events} eventos</div>
      <div class="value num">${fmtNum((r.tpr_24h || 0) * 100, 0)}<small>% TPR@24h</small></div>
      <div class="foot">${ok ? chip('normal', ['✓', 'atende ≥ 80%']) : chip('critico', ['✗', 'abaixo de 80%'])}</div>
      <div class="foot" style="margin-top:6px">antecedência mediana <b>${fmtNum(r.median_lead_h, 0)} h</b> · detectados antes do evento ${fmtNum((r.tpr_0h || 0) * 100, 0)}%</div>
      <div class="foot">falsos alarmes: ${fmtNum(r.fa_per_hive_week, 3)} por colmeia·semana · fusão <span class="mono">${esc(r.mode)}</span>, limiar ${fmtNum(r.threshold, 2)}</div></div>`;
  };
  const q = R.queen;
  el.innerHTML = `
    <div class="card" style="margin-bottom:14px"><div class="row" style="justify-content:space-between">
      <div><h3>Critério de validação do projeto</h3><div class="sub" style="margin:0">TPR ≥ 80% com antecedência ≥ 24 h · conjunto de teste independente:
        ${v.apiaries} apiários, ${v.hives} colmeias, ${v.days} dias (dados sintéticos rotulados)</div></div>
      <div class="badge-crit" style="font-size:16px">${v.passed ? chip('normal', ['✓', 'CRITÉRIO ATENDIDO']) : chip('critico', ['✗', 'CRITÉRIO NÃO ATENDIDO'])}</div></div></div>
    <div class="grid g-3">${ks.map(card).join('')}</div>
    ${v.cv ? cvCard(v.cv, ks) : ''}
    <div class="grid g-2" style="margin-top:14px">
      <div class="card"><h3>Ablação: regras/física × ML × híbrido</h3><div class="sub">TPR@24h por tipo de evento · linha tracejada = meta de 80%</div>
        <div class="chart tall" id="ch-ablation"></div></div>
      <div class="card"><h3>Antecedência de cada evento detectado</h3><div class="sub">horas entre o 1º alerta e o evento de referência · tracejado = 24 h</div>
        <div class="chart tall" id="ch-leads"></div></div>
    </div>
    <div class="grid g-2" style="margin-top:14px">
      <div class="card"><h3>Margem de erro do gêmeo (questão de pesquisa 3)</h3><div class="sub">Quão bem a réplica reproduz o estado da colônia</div>
        <dl class="kv">
          <dt>Temperatura do ninho (física calibrada × sensor)</dt><dd>MAE <b>${fmtNum(v.fidelity.thermal_mae_c, 2)} °C</b> · P90 ${fmtNum(v.fidelity.thermal_p90_abs_c, 2)} °C · viés ${fmtNum(v.fidelity.thermal_bias_c, 2)} °C</dd>
          <dt>Reserva de mel (peso → estimativa × verdade)</dt><dd>MAE <b>${fmtNum(v.fidelity.reserve_mae_kg, 2)} kg</b> · P90 ${fmtNum(v.fidelity.reserve_p90_abs_kg, 2)} kg · viés ${fmtNum(v.fidelity.reserve_bias_kg, 2)} kg</dd>
        </dl></div>
      <div class="card"><h3>Orfandade (não antecipável)</h3><div class="sub">Mede-se o atraso de detecção após a perda da rainha</div>
        <dl class="kv"><dt>Eventos</dt><dd>${q.n_events}</dd><dt>Detectados em até 72 h</dt><dd><b>${fmtNum((q.detected_72h || 0) * 100, 0)}%</b></dd>
        <dt>Atraso mediano</dt><dd>${fmtNum(q.median_delay_h, 0)} h</dd><dt>Falsos alarmes</dt><dd>${fmtNum(q.fa_per_hive_week, 3)} / colmeia·semana</dd></dl></div>
    </div>`;
  const cats = ks.map((k) => KIND[k]);
  groupedBars('ch-ablation', cats, [
    { name: 'Só regras/física', color: C.s1, data: ks.map((k) => Math.round((v.results.rules[k].tpr_24h || 0) * 100)) },
    { name: 'Só ML', color: C.s2, data: ks.map((k) => Math.round((v.results.ml[k].tpr_24h || 0) * 100)) },
    { name: 'Híbrido', color: C.s3, data: ks.map((k) => Math.round((R[k].tpr_24h || 0) * 100)) },
  ], { unit: '%', max: 100, marks: [{ y: 80, label: 'meta 80%' }] });
  stripPlot('ch-leads', ks.map((k, i) => ({ name: KIND[k], color: [C.s1, C.s2, C.s3][i], values: R[k].leads_h || [] })), { mark: { x: 24, label: '24 h' } });
}

// ----------------------------------------------------------------- laço
async function loop() {
  await refreshApiary();
  if (S.view === 'colmeia') refreshHive();
  if (S.view === 'lab') renderLab();
}
(async function init() {
  connectWS();
  await refreshApiary();
  await refreshAlerts();
  route();
  setInterval(loop, 2000);
})();
