// Painel do Gêmeo Digital de um Apiário (sem build: módulos ES nativos).
// Três telas: Apiário (visão geral), Colmeia (réplica e leituras) e Alertas.
import { C, fmtTs, fmtNum, lineChart, resizeAll } from './charts.js?v=3';
import { renderTwin } from './twin-svg.js?v=3';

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
// os três riscos mostrados no painel
const RISKS = { swarm: 'Enxame', heat: 'Calor', food: 'Fome' };
// o que fazer, em uma frase, para cada tipo de alerta
const ACTION = {
  swarm: 'Dar mais espaço na caixa ou dividir a colônia.',
  heat: 'Sombrear e ventilar a colmeia.',
  food: 'Alimentar a colônia.',
  queen: 'Abrir a caixa e procurar a rainha.',
  swarm_now: 'Procurar o enxame perto do apiário.',
  heat_now: 'Ligar o ventilador.',
  tilt: 'Verificar se a caixa tombou.',
  offline: 'Verificar a energia e a conexão do ESP32.',
  sensor_fault: 'Verificar o sensor.',
};
const LEVEL = { normal: ['✓', 'Normal'], atencao: ['!', 'Atenção'], alerta: ['▲', 'Alerta'], critico: ['⬢', 'Crítico'] };
const SEV = { media: ['!', 'Atenção'], alta: ['▲', 'Alerta'], critica: ['⬢', 'Crítico'], info: ['i', 'Aviso'] };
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
const S = { view: 'apiario', apiary: null, hive: null, snap: null, hist: null, alerts: [], lastHist: 0 };

// ----------------------------------------------------------------- tempo real (WebSocket)
function connectWS() {
  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`);
  ws.onclose = () => setTimeout(connectWS, 2000);
  ws.onmessage = (m) => {
    const ev = JSON.parse(m.data);
    switch (ev.type) {
      case 'analysis':
        if (ev.hive === S.hive && S.view === 'colmeia') scheduleHive();
        break;
      case 'reading':
        if (ev.hive === S.hive && S.snap) { S.snap.latest = ev.data; if (S.view === 'colmeia') renderTwin($('#twin-svg'), S.snap); }
        break;
      case 'alert_open':
        toast(`<b>${esc(ev.alert.hive)}</b> · ${esc(ev.alert.title)}`, ev.alert.severity);
        refreshAlerts();
        break;
      case 'alert_close': refreshAlerts(); break;
      case 'ack':
        if (ev.timeout) toast(`O ESP32 da ${esc(ev.hive)} não confirmou o comando`, 'alta');
        if (ev.hive === S.hive) scheduleHive();
        break;
      case 'lab_event':
        if (ev.event === 'swarm_takeoff') toast(`🐝 <b>${esc(ev.hive)}</b>: o enxame saiu`, 'critica');
        break;
      case 'reset': location.reload(); break;
      default: break;
    }
  };
  setInterval(() => { if (ws.readyState === 1) ws.send('ping'); }, 20000);
}

// ----------------------------------------------------------------- navegação
function route() {
  const [, view, arg] = (location.hash || '#/apiario').split('/');
  S.view = ['apiario', 'colmeia', 'alertas'].includes(view) ? view : 'apiario';
  if (S.view === 'colmeia' && arg) {
    S.hive = decodeURIComponent(arg);
    if ([...$('#hive-select').options].some((o) => o.value === S.hive)) $('#hive-select').value = S.hive;
  }
  $$('.view').forEach((v) => v.classList.toggle('active', v.id === `view-${S.view}`));
  $$('#tabs a').forEach((a) => a.classList.toggle('active', a.dataset.view === S.view));
  if (S.view === 'apiario') renderApiary();
  if (S.view === 'colmeia') { S.lastHist = 0; refreshHive(true); }
  if (S.view === 'alertas') refreshAlerts();
  setTimeout(resizeAll, 30);
}
window.addEventListener('hashchange', route);

// ----------------------------------------------------------------- topo + apiário
async function refreshApiary() {
  try { S.apiary = await api('/api/apiary'); } catch { return; }
  const a = S.apiary;
  $('#apiary-name').textContent = `${a.apiary} · ${a.hives.length} colmeias`;
  $('#clock').textContent = fmtTs(a.clock.ts);
  $('#mqtt-dot').className = `dot ${a.mqtt.connected ? 'ok' : 'bad'}`;
  const w = a.weather || {};
  $('#weather-pill').innerHTML = w.t_amb !== undefined ? `ar <b>${fmtNum(w.t_amb, 1)} °C</b>` : 'clima —';
  const names = a.hives.map((h) => h.hive);
  const sel = $('#hive-select');
  const opts = names.map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join('');
  if (sel.dataset.sig !== opts) { sel.innerHTML = opts; sel.dataset.sig = opts; }
  if (!S.hive && names.length) S.hive = names[0];
  if (S.hive) sel.value = S.hive;
  if (S.view === 'apiario') renderApiary();
}

function renderApiary() {
  const a = S.apiary;
  if (!a) return;
  const hs = a.hives;
  const online = hs.filter((h) => h.sync !== 'offline').length;
  const act = S.alerts.filter((x) => !x.closed_at).length;
  $('#kpis').innerHTML = `
    <div class="card kpi"><div class="label">Colmeias enviando dados</div><div class="value num">${online}<small>/ ${hs.length}</small></div></div>
    <div class="card kpi"><div class="label">Alertas ativos</div><div class="value num">${act}</div></div>
    <div class="card kpi"><div class="label">Temperatura do ar</div><div class="value num">${fmtNum((a.weather || {}).t_amb, 1)}<small>°C</small></div></div>`;
  $('#comb').innerHTML = hs.map(hiveCard).join('') || '<div class="empty">Nenhuma colmeia enviou dados ainda.</div>';
  $$('#comb .hex').forEach((el) => el.addEventListener('click', () => { location.hash = `#/colmeia/${encodeURIComponent(el.dataset.h)}`; }));
  renderAlertList($('#apiary-alerts'), S.alerts.filter((x) => !x.closed_at).slice(0, 5));
}

function riskBar(v, thr) {
  return `<span class="bar"><i style="width:${Math.round(v * 100)}%;background:${riskColor(v, thr)}"></i></span>`;
}
function hiveCard(h) {
  const r = h.risks || {};
  const th = (S.apiary.model && S.apiary.model.thresholds) || {};
  return `<div class="hex" data-h="${esc(h.hive)}" tabindex="0">
    <div class="hex-badge">${h.sync === 'offline' ? chip('offline', ['○', 'Sem sinal']) : levelChip(h.level)}</div>
    <div class="hx-top"><span class="hx-name">${esc(h.label || h.hive)}</span></div>
    <div class="hx-vals">
      <div>Peso<b>${fmtNum(h.latest.weight_kg, 1)} kg</b></div>
      <div>Ninho<b>${fmtNum(h.latest.t_brood_c, 1)} °C</b></div>
    </div>
    ${Object.entries(RISKS).map(([k, name]) => `<div class="hx-bar"><span>${name}</span>${riskBar(r[k] || 0, th[k] || 0.5)}<span class="num" style="text-align:right">${Math.round((r[k] || 0) * 100)}%</span></div>`).join('')}
  </div>`;
}
function riskColor(v, thr) {
  if (v >= Math.max(0.85, thr)) return C.critical;
  if (v >= thr) return C.serious;
  if (v >= thr * 0.6) return C.warning;
  return C.good;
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
    try { S.hist = await api(`/api/hives/${encodeURIComponent(S.hive)}/history?hours=72`); } catch { return; }
    renderHiveCharts();
  }
}

function renderHive() {
  const h = S.snap;
  if (!h) return;
  const a = h.analysis || {};
  const st = a.state || {};
  const L = h.latest || {};
  $('#hive-status').innerHTML = h.sync === 'offline' ? chip('offline', ['○', 'Sem sinal']) : levelChip(h.level);
  renderTwin($('#twin-svg'), h);
  const tile = (label, value, unit) => `<div class="tile"><div class="label">${label}</div><div class="value">${value}<small> ${unit}</small></div></div>`;
  $('#tiles').innerHTML = [
    tile('Peso', fmtNum(L.weight_kg ?? st.weight_kg, 1), 'kg'),
    tile('Mel (estimado)', fmtNum(st.reserve_kg, 1), 'kg'),
    tile('Temperatura do ninho', fmtNum(L.t_brood_c ?? st.t_brood, 1), '°C'),
    tile('Umidade', fmtNum(L.rh_hive, 0), '%'),
  ].join('');
  const risks = a.risks || {};
  const thr = a.thresholds || {};
  const openByKind = Object.fromEntries((h.alerts || []).map((x) => [x.kind, x]));
  $('#risks').innerHTML = Object.entries(RISKS).map(([k, name]) => {
    const v = risks[k] || 0;
    const al = openByKind[k];
    return `<div class="risk-row"><div class="rname">${name}</div><div>${riskBar(v, thr[k] || 0.5)}</div><div class="rval">${Math.round(v * 100)}%</div></div>
      ${al ? `<div class="explain">${sevChip(al.severity)} <b>${esc(al.title)}.</b> O que fazer: ${ACTION[k]}</div>` : ''}`;
  }).join('');
  const fanBtn = $('#btn-fan');
  fanBtn.classList.toggle('on', !!h.fan);
  fanBtn.textContent = h.fan ? 'Ventilador ligado · desligar' : 'Ventilador desligado · ligar';
  const c = (h.commands || [])[0];
  $('#cmd-log').innerHTML = c
    ? `Último comando: ${fmtTs(c.sent_at)} · ${c.ok === true ? '<span class="pass">✓ ESP32 confirmou</span>' : c.ok === false ? '<span class="fail">✗ sem confirmação</span>' : '<span class="faint">⏳ aguardando o ESP32</span>'}`
    : '<span class="faint">Nenhum comando enviado.</span>';
}

function renderHiveCharts() {
  const H = S.hist;
  if (!H || !H.ts) return;
  const ms = H.ts.map((t) => t * 1000);
  const ser = (col) => ms.map((t, i) => [t, H[col] ? H[col][i] : null]);
  lineChart('ch-weight', [{ name: 'Peso', color: C.s1, data: ser('weight_kg') }], { unit: 'kg', digits: 1 });
  const amb = H.weather ? H.weather.ts.map((t, i) => [t * 1000, H.weather.t_amb[i]]) : [];
  lineChart('ch-temp', [
    { name: 'Ninho', color: C.s1, data: ser('t_brood_c') },
    { name: 'Ar externo', color: C.s3, data: amb },
  ], { unit: '°C', digits: 1 });
}

$('#hive-select').addEventListener('change', (e) => { location.hash = `#/colmeia/${encodeURIComponent(e.target.value)}`; });
$('#btn-fan').addEventListener('click', async () => {
  const on = !(S.snap && S.snap.fan);
  try {
    await api(`/api/hives/${encodeURIComponent(S.hive)}/command`, { method: 'POST', body: { cmd: 'fan', on } });
    toast(`Comando enviado: ${on ? 'ligar' : 'desligar'} o ventilador da ${esc(S.hive)}`);
    refreshHive();
  } catch (e) { toast(`Falha ao enviar: ${esc(e.message)}`, 'alta'); }
});

// ----------------------------------------------------------------- alertas
async function refreshAlerts() {
  try { S.alerts = await api('/api/alerts?limit=100'); } catch { return; }
  const active = S.alerts.filter((a) => !a.closed_at);
  $('#tab-alert-count').textContent = active.length ? `(${active.length})` : '';
  if (S.view === 'alertas') renderAlertsTable();
  if (S.view === 'apiario') renderApiary();
}
function renderAlertList(el, list) {
  el.innerHTML = list.length ? list.map((a) => `<div class="alert-item">${sevChip(a.severity)}
      <div class="at"><a href="#/colmeia/${encodeURIComponent(a.hive)}">${esc(a.hive)}</a> · ${esc(a.title)}</div>
      <div class="when">${fmtTs(a.opened_at)}</div></div>`).join('')
    : `<div class="empty">${chip('normal', ['✓', 'Nenhum alerta ativo'])}</div>`;
}
function renderAlertsTable() {
  const list = [...S.alerts].sort((x, y) => (!!x.closed_at - !!y.closed_at) || (y.opened_at - x.opened_at)).slice(0, 50);
  $('#alerts-table').innerHTML = list.length ? `<table class="tbl"><tr><th>Situação</th><th>Colmeia</th><th>Alerta</th><th>O que fazer</th><th>Quando</th></tr>
    ${list.map((a) => `<tr><td>${a.closed_at ? '<span class="faint">✓ resolvido</span>' : sevChip(a.severity)}</td>
      <td><a href="#/colmeia/${encodeURIComponent(a.hive)}">${esc(a.hive)}</a></td>
      <td><b>${esc(a.title)}</b></td><td class="muted">${ACTION[a.kind] || '—'}</td>
      <td class="num">${fmtTs(a.opened_at)}</td></tr>`).join('')}</table>`
    : '<div class="empty">Nenhum alerta até agora.</div>';
}

// ----------------------------------------------------------------- laço
async function loop() {
  await refreshApiary();
  if (S.view === 'colmeia') refreshHive();
}
(async function init() {
  connectWS();
  await refreshApiary();
  await refreshAlerts();
  route();
  setInterval(loop, 2000);
  setInterval(refreshAlerts, 10000);
})();
