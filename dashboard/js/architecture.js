// Aba "Arquitetura": diagrama do sistema, tópicos MQTT, payload e sensores.
// Conteúdo estático (documentação viva dentro do próprio painel).

const box = (x, y, w, h, title, lines = [], accent = 'var(--honey)') => `
  <g>
    <rect x="${x}" y="${y}" width="${w}" height="${h}" rx="12" fill="var(--surface-2)" stroke="var(--border-2)"/>
    <rect x="${x}" y="${y}" width="4" height="${h}" rx="2" fill="${accent}"/>
    <text x="${x + 16}" y="${y + 24}" fill="var(--ink)" font-size="14" font-weight="650">${title}</text>
    ${lines.map((l, i) => `<text x="${x + 16}" y="${y + 44 + i * 17}" fill="var(--ink-2)" font-size="12">${l}</text>`).join('')}
  </g>`;

const arrow = (x1, y1, x2, y2, label = '', dy = -6) => {
  const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
  return `<g>
    <line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="var(--ink-3)" stroke-width="2" marker-end="url(#arr)"/>
    ${label ? `<text x="${mx}" y="${my + dy}" fill="var(--ink-2)" font-size="11" text-anchor="middle">${label}</text>` : ''}
  </g>`;
};

function diagram() {
  return `<svg viewBox="0 0 1180 560" role="img" aria-label="Arquitetura do gêmeo digital do apiário">
  <defs>
    <marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M0,0 L10,5 L0,10 z" fill="var(--ink-3)"/>
    </marker>
  </defs>

  <!-- camada física -->
  <text x="20" y="22" fill="var(--ink-3)" font-size="11" letter-spacing=".08em">CAMADA FÍSICA / BORDA</text>
  ${box(20, 34, 300, 168, 'ESP32 na colmeia (Wokwi)', [
    'HX711 + célula de carga → peso',
    'DS18B20 no ninho · DHT22 na melgueira',
    'Microfone → FFT 512 pts (bandas, piping)',
    'MPU6050 → vibração e inclinação',
    'Barreiras IR na entrada → tráfego',
    'Relé do ventilador · OLED · LEDs'], 'var(--s1)')}
  ${box(20, 222, 300, 132, 'Colmeias virtuais (simulator/world.py)', [
    'Dinâmica populacional (Khoury 2011/13)',
    'Termorregulação, néctar, enxameação',
    'Mesmo payload v1 dos ESP32',
    'Relógio acelerado (até 3600×)'], 'var(--s3)')}
  ${box(20, 374, 300, 112, 'Fontes externas', [
    'Open-Meteo: clima + previsão 48 h',
    'Diário do apicultor (inspeções,',
    'colheitas, alimentação)'], 'var(--s4)')}

  <!-- broker -->
  <text x="400" y="22" fill="var(--ink-3)" font-size="11" letter-spacing=".08em">TRANSPORTE</text>
  ${box(400, 150, 230, 150, 'Broker MQTT', [
    'Mosquitto / amqtt (TCP 1883, WS 9001)',
    'QoS 1 · LWT status retido',
    'apiario/v1/&lt;apiário&gt;/&lt;colmeia&gt;/…',
    'telemetry · status · cmd · ack'], 'var(--honey)')}

  <!-- gêmeo -->
  <text x="710" y="22" fill="var(--ink-3)" font-size="11" letter-spacing=".08em">GÊMEO DIGITAL (twin/)</text>
  ${box(710, 34, 450, 112, 'Estado sincronizado por colmeia', [
    'Validação de esquema (pydantic) e faixas físicas',
    'Janelas 6 h / 24 h / 72 h de features (pandas)',
    'Histórico em SQLite (WAL) · reinício sem perda'], 'var(--s1)')}
  ${box(710, 162, 220, 150, 'Modelo físico', [
    'Equilíbrio térmico do ninho',
    'Calibração online (força,',
    'sombra) com prior de tráfego',
    'Projeção 48 h c/ previsão',
    'Reserva de mel e dias até 3 kg'], 'var(--s2)')}
  ${box(940, 162, 220, 150, 'Modelo de dados', [
    'Gradient boosting por risco',
    'Regras da literatura (piping,',
    'Δpeso, cânion do café, IR)',
    'Fusão híbrida + histerese',
    'Explicação por z-score'], 'var(--s5)')}
  ${box(710, 328, 450, 92, 'Alertas e controle em malha fechada', [
    'Enxameação · estresse térmico · estresse alimentar · orfandade',
    'Ventilação automática → comando MQTT → ACK do ESP32'], 'var(--critical)')}

  <!-- interface -->
  <text x="710" y="448" fill="var(--ink-3)" font-size="11" letter-spacing=".08em">INTERFACE</text>
  ${box(710, 460, 450, 82, 'Painel web (este)', [
    'FastAPI REST + WebSocket /ws · ECharts · SVG do gêmeo',
    'Apiário · colmeia · alertas · laboratório · validação'], 'var(--honey)')}

  ${arrow(320, 118, 400, 196, 'telemetria a cada 15 min', -10)}
  ${arrow(320, 288, 400, 252, 'mesmo protocolo', 16)}
  ${arrow(400, 270, 320, 300, '')}
  ${arrow(630, 210, 710, 90, 'assina', -4)}
  ${arrow(710, 380, 630, 270, 'cmd (ventilador, tara)', 22)}
  ${arrow(320, 430, 710, 236, 'HTTP', -6)}
  ${arrow(820, 146, 820, 162)}
  ${arrow(1050, 146, 1050, 162)}
  ${arrow(935, 312, 935, 328)}
  ${arrow(935, 420, 935, 460)}
  </svg>`;
}

const TOPICS = [
  ['apiario/v1/{apiário}/{colmeia}/telemetry', 'ESP32 / simulador → gêmeo', '1', 'não', 'Leitura completa dos sensores (JSON v1)'],
  ['apiario/v1/{apiário}/{colmeia}/status', 'ESP32 → gêmeo', '1', 'sim', '"online" ao conectar; "offline" via LWT (última vontade)'],
  ['apiario/v1/{apiário}/{colmeia}/cmd', 'gêmeo → ESP32', '1', 'risco: sim', 'fan, tare, interval, identify, reboot, risk'],
  ['apiario/v1/{apiário}/{colmeia}/ack', 'ESP32 → gêmeo', '1', 'não', 'Confirmação do comando (id, ok, detalhe)'],
  ['apiario/v1/{apiário}/_world/clock', 'simulador → gêmeo', '0', 'não', 'Relógio simulado (modo laboratório)'],
  ['apiario/v1/{apiário}/_world/weather', 'simulador → gêmeo', '0', 'não', 'Clima atual + série de previsão'],
  ['apiario/v1/{apiário}/_world/truth', 'simulador → gêmeo', '0', 'não', 'Estado verdadeiro (só para comparar o gêmeo)'],
  ['apiario/v1/{apiário}/_world/events', 'simulador → gêmeo', '1', 'não', 'Eventos reais: saída de enxame, início de estresse'],
  ['apiario/v1/{apiário}/_world/control', 'gêmeo → simulador', '1', 'não', 'Velocidade, pausa, injeção de eventos'],
];

const SENSORS = [
  ['Peso', 'HX711 + célula 50 kg', 'GPIO 16 (DT) · 17 (SCK)', 'Néctar, reservas, saída do enxame (−1,5 a −3 kg)'],
  ['Temperatura do ninho', 'DS18B20 (OneWire)', 'GPIO 4', 'Termorregulação a 34,5 °C; estresse > 36 °C; +1,5–3,4 °C antes do enxame'],
  ['Temperatura/umidade interna', 'DHT22', 'GPIO 27', 'Ventilação e evaporação'],
  ['Som', 'Microfone MEMS/eletreto → ADC', 'GPIO 34', 'FFT: banda 400–500 Hz (piping/tooting), frequência dominante'],
  ['Vibração / inclinação', 'MPU6050 (I²C)', 'GPIO 21 (SDA) · 22 (SCL)', 'Agitação da colônia; tombamento/furto da colmeia'],
  ['Tráfego na entrada', '2 barreiras IR (direção)', 'GPIO 32 · 33', 'Abelhas campeiras/min; força da colônia'],
  ['Atuador', 'Relé do ventilador', 'GPIO 26', 'Resfriamento em malha fechada'],
  ['Clima', 'API Open-Meteo', '—', 'Temperatura, chuva, vento, radiação e previsão 48 h'],
  ['Diário', 'Apicultor (painel)', '—', 'Inspeções, rainha, realeiras, colheitas, alimentação'],
];

const PAYLOAD = `{
  "v": 1, "hive": "colmeia-esp32", "seq": 42, "ts": 1733400000,
  "uptime_s": 420, "src": "esp32",
  "weight_kg": 47.31,
  "t_brood_c": 34.56, "t_hive_c": 31.2, "rh_hive": 58.4,
  "sound": { "f_dom_hz": 236.7, "rms": 0.12, "piping_ratio": 0.08,
             "bands": [0.08, 0.41, 0.27, 0.15, 0.09] },
  "vib":   { "rms_mg": 9.4, "tilt_deg": 1.1 },
  "traffic": { "in_pm": 41.0, "out_pm": 44.0 },
  "fan": false, "rssi": -61
}`;

const CMD = `// gêmeo → ESP32  (apiario/v1/apiario-demo/colmeia-esp32/cmd)
{ "id": "c-17", "cmd": "fan", "on": true }
{ "id": "c-18", "cmd": "tare" }
{ "id": "risk", "cmd": "risk", "level": "alta", "kind": "heat" }

// ESP32 → gêmeo  (…/ack)
{ "id": "c-17", "ok": true, "detail": "fan=on" }`;

const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const table = (head, rows, mono = false) => `<table class="tbl"><thead><tr>${head.map((h) => `<th>${h}</th>`).join('')}</tr></thead>
  <tbody>${rows.map((r) => `<tr>${r.map((c, i) => `<td${i === 0 && mono ? ' class="mono"' : ''}>${esc(c)}</td>`).join('')}</tr>`).join('')}</tbody></table>`;

export function architectureHTML() {
  return `
  <div class="card arch" style="margin-bottom:14px">
    <h3>Arquitetura do gêmeo digital do apiário</h3>
    <div class="sub">Do sensor ao alerta: a mesma mensagem MQTT vem do ESP32 (Wokwi) ou das colmeias virtuais; o gêmeo funde física e dados.</div>
    ${diagram()}
  </div>
  <div class="grid g-2">
    <div class="card">
      <h3>Payload de telemetria (v1)</h3>
      <div class="sub">Publicado a cada 15 min (intervalo configurável por comando). <span class="mono">ts</span> em segundos Unix (0 = gêmeo carimba).</div>
      <pre class="code">${esc(PAYLOAD)}</pre>
    </div>
    <div class="card">
      <h3>Comandos e confirmações</h3>
      <div class="sub">QoS 1 com confirmação explícita; sem ACK em 15 s o comando aparece como "sem resposta".</div>
      <pre class="code">${esc(CMD)}</pre>
    </div>
  </div>
  <div class="card" style="margin-top:14px">
    <h3>Tópicos MQTT</h3>
    <div class="sub">Raiz <span class="mono">apiario/v1</span> · um nó por colmeia · tópicos <span class="mono">_world</span> existem só no modo laboratório</div>
    ${table(['Tópico', 'Direção', 'QoS', 'Retido', 'Conteúdo'], TOPICS, true)}
  </div>
  <div class="card" style="margin-top:14px">
    <h3>Sensores e o que cada um revela</h3>
    <div class="sub">Pinagem do ESP32 DevKit v1 usada no firmware e no diagrama do Wokwi</div>
    ${table(['Grandeza', 'Sensor', 'Pinos', 'Uso no gêmeo'], SENSORS)}
  </div>`;
}
