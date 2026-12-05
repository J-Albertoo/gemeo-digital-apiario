// Gráficos (ECharts) seguindo as regras de visualização do projeto:
// linhas de 2 px, sem marcador fixo (só no hover), grade discreta, um único eixo Y por gráfico,
// legenda sempre que há >= 2 séries, tooltip com cruz em séries temporais, cores fixas por entidade.
export const C = {
  s1: '#338ced', s2: '#e76624', s3: '#00a888', s4: '#d28e05', s5: '#e24d8b', s6: '#0aac23',
  ink: '#f1ebe0', ink2: '#a89f90', ink3: '#7c7467', grid: '#2e2820', axis: '#4a4237', surface: '#1e1a14',
  good: '#0aac23', warning: '#fbb315', serious: '#f18a59', critical: '#dc3c3d', honey: '#e3a32b',
};
// rampa sequencial (um único matiz, claro→escuro invertido para fundo escuro: escuro = pouca energia)
export const SEQ = ['#1e1a14', '#0e3d7e', '#0f4a96', '#1757ac', '#1b64be', '#2370cd', '#257de0', '#338ced', '#519ced', '#6aabf1', '#84b9f3', '#9dc8f7', '#cce3fd'];

const TZ = 'America/Sao_Paulo';
const fmtFull = new Intl.DateTimeFormat('pt-BR', { timeZone: TZ, day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
const fmtHour = new Intl.DateTimeFormat('pt-BR', { timeZone: TZ, hour: '2-digit', minute: '2-digit' });
const fmtDay = new Intl.DateTimeFormat('pt-BR', { timeZone: TZ, day: '2-digit', month: '2-digit' });
export const fmtTs = (s) => (s ? fmtFull.format(new Date(s * 1000)) : '—');
export const fmtNum = (v, d = 1) => (v === null || v === undefined || Number.isNaN(v) ? '—' : Number(v).toLocaleString('pt-BR', { minimumFractionDigits: d, maximumFractionDigits: d }));

const charts = new Map();

export function chart(id) {
  const el = document.getElementById(id);
  if (!el) return null;
  let c = charts.get(id);
  if (!c || c.isDisposed()) {
    c = echarts.init(el, null, { renderer: 'canvas' });
    charts.set(id, c);
  }
  return c;
}
window.addEventListener('resize', () => charts.forEach((c) => c.resize()));
export function resizeAll() { charts.forEach((c) => c.resize()); }

function axisTime(span) {
  return {
    type: 'time',
    axisLine: { lineStyle: { color: C.axis } },
    axisTick: { show: false },
    splitLine: { show: false },
    axisLabel: {
      color: C.ink2, fontSize: 11, hideOverlap: true,
      formatter: (v) => (span > 36 * 3600 * 1000 ? fmtDay.format(new Date(v)) : fmtHour.format(new Date(v))),
    },
  };
}
function axisVal(name, extra = {}) {
  return {
    type: 'value', name, nameTextStyle: { color: C.ink3, fontSize: 11, align: 'left' }, scale: true,
    axisLine: { show: false }, axisTick: { show: false },
    splitLine: { lineStyle: { color: C.grid } },
    axisLabel: { color: C.ink2, fontSize: 11 },
    ...extra,
  };
}
const tooltipAxis = (unit, digits = 2) => ({
  trigger: 'axis', backgroundColor: '#27211a', borderColor: 'rgba(255,255,255,0.14)', textStyle: { color: C.ink, fontSize: 12 },
  axisPointer: { type: 'line', lineStyle: { color: C.ink3, width: 1 } },
  formatter: (ps) => {
    if (!ps.length) return '';
    const t = fmtFull.format(new Date(ps[0].value[0]));
    return `<div style="color:${C.ink2};margin-bottom:4px">${t}</div>` + ps.filter((p) => p.value[1] !== null && p.value[1] !== undefined)
      .map((p) => `<div style="display:flex;gap:8px;align-items:center"><span style="width:10px;height:3px;background:${p.color};display:inline-block"></span>${p.seriesName}<b style="margin-left:auto;padding-left:12px">${fmtNum(p.value[1], digits)} ${unit}</b></div>`).join('');
  },
});
const legend = (show) => ({ show, top: 0, right: 0, textStyle: { color: C.ink2, fontSize: 11.5 }, itemWidth: 14, itemHeight: 3, icon: 'rect' });

/** séries: [{name, data:[[ms, v],...], color, dashed, area, step}] */
export function lineChart(id, series, { unit = '', digits = 2, yMin, yMax, marks = [], bands = [], markAreas = [] } = {}) {
  const c = chart(id);
  if (!c) return;
  const all = series.flatMap((s) => s.data.map((d) => d[0]));
  const span = all.length ? Math.max(...all) - Math.min(...all) : 0;
  const multi = series.length > 1;
  const opt = {
    animation: false,
    grid: { left: 44, right: 14, top: multi ? (marks.length ? 36 : 28) : 16, bottom: 24 },
    legend: legend(multi),
    tooltip: tooltipAxis(unit, digits),
    xAxis: axisTime(span),
    yAxis: axisVal(unit, { min: yMin, max: yMax }),
    series: series.map((s, i) => ({
      name: s.name, type: 'line', data: s.data, showSymbol: false, symbolSize: 8, connectNulls: false,
      step: s.step || false,
      lineStyle: { width: s.width || 2, color: s.color, type: s.dashed ? [5, 4] : 'solid' },
      itemStyle: { color: s.color },
      areaStyle: s.area ? { color: s.color, opacity: 0.12 } : undefined,
      emphasis: { focus: 'series', lineStyle: { width: 2.5 } },
      markLine: i === 0 && marks.length ? {
        symbol: 'none', silent: true, animation: false,
        label: { color: C.ink2, fontSize: 10.5, position: 'insideStartTop', formatter: (p) => p.name },
        data: marks.map((m) => ({ name: m.label, yAxis: m.y, lineStyle: { color: m.color || C.ink3, type: [4, 4], width: 1 } })),
      } : undefined,
      markArea: i === 0 && (bands.length || markAreas.length) ? {
        silent: true, animation: false,
        data: [
          ...bands.map((b) => [{ yAxis: b.from, itemStyle: { color: b.color || 'rgba(255,255,255,0.035)' }, name: b.label,
            label: { color: C.ink3, fontSize: 10, position: 'insideTopLeft' } }, { yAxis: b.to }]),
          ...markAreas.map((a) => [{ xAxis: a.from, itemStyle: { color: a.color || 'rgba(227,163,43,0.08)' }, name: a.label,
            label: { color: C.ink3, fontSize: 10, position: 'insideTop' } }, { xAxis: a.to }]),
        ],
      } : undefined,
    })),
  };
  c.setOption(opt, true);
}

export function heatmap(id, ts, rows, rowNames) {
  const c = chart(id);
  if (!c) return;
  const data = [];
  ts.forEach((t, i) => rows.forEach((r, j) => { const v = r[i]; if (v !== null && v !== undefined) data.push([i, j, v]); }));
  const labels = ts.map((t) => t * 1000);
  const span = labels.length ? labels[labels.length - 1] - labels[0] : 0;
  c.setOption({
    animation: false,
    grid: { left: 70, right: 14, top: 10, bottom: 46 },
    tooltip: {
      backgroundColor: '#27211a', borderColor: 'rgba(255,255,255,0.14)', textStyle: { color: C.ink, fontSize: 12 },
      formatter: (p) => `${fmtFull.format(new Date(labels[p.value[0]]))}<br>${rowNames[p.value[1]]}: <b>${fmtNum(p.value[2] * 100, 1)}%</b> da energia`,
    },
    xAxis: {
      type: 'category', data: labels, axisTick: { show: false }, axisLine: { lineStyle: { color: C.axis } },
      axisLabel: { color: C.ink2, fontSize: 11, interval: Math.max(0, Math.floor(labels.length / 6)),
        formatter: (v) => (span > 36 * 3600e3 ? fmtDay.format(new Date(+v)) : fmtHour.format(new Date(+v))) },
    },
    yAxis: { type: 'category', data: rowNames, axisTick: { show: false }, axisLine: { show: false }, axisLabel: { color: C.ink2, fontSize: 11 } },
    visualMap: {
      min: 0, max: 0.4, calculable: false, orient: 'horizontal', left: 'center', bottom: 0, itemHeight: 120, itemWidth: 10,
      text: ['40%+', '0%'], textStyle: { color: C.ink2, fontSize: 10.5 }, inRange: { color: SEQ },
    },
    series: [{ type: 'heatmap', data, progressive: 0 }],
  }, true);
}

export function groupedBars(id, categories, series, { unit = '', max, marks = [] } = {}) {
  const c = chart(id);
  if (!c) return;
  c.setOption({
    animation: false,
    grid: { left: 44, right: 14, top: 30, bottom: 40 },
    legend: legend(series.length > 1),
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow', shadowStyle: { color: 'rgba(255,255,255,0.04)' } },
      backgroundColor: '#27211a', borderColor: 'rgba(255,255,255,0.14)', textStyle: { color: C.ink, fontSize: 12 },
      valueFormatter: (v) => `${fmtNum(v, 0)}${unit}` },
    // todas as categorias visíveis; nomes compostos quebram em duas linhas
    xAxis: { type: 'category', data: categories, axisTick: { show: false }, axisLine: { lineStyle: { color: C.axis } },
      axisLabel: { color: C.ink2, interval: 0, lineHeight: 14, formatter: (v) => (v.length > 11 ? v.replace(' ', '\n') : v) } },
    yAxis: axisVal('', { max, min: 0, scale: false, axisLabel: { color: C.ink2, formatter: (v) => `${v}${unit}` } }),
    series: series.map((s, i) => ({
      name: s.name, type: 'bar', data: s.data, barMaxWidth: 26, barGap: '12%',
      itemStyle: { color: s.color, borderRadius: [4, 4, 0, 0], borderColor: C.surface, borderWidth: 1 },
      label: { show: true, position: 'top', color: C.ink2, fontSize: 10.5, formatter: (p) => `${fmtNum(p.value, 0)}${unit}` },
      markLine: i === 0 && marks.length ? { symbol: 'none', silent: true,
        data: marks.map((m) => ({ yAxis: m.y, name: m.label, lineStyle: { color: C.ink2, type: [4, 4], width: 1 } })),
        // a linha é explicada no subtítulo do cartão; um rótulo aqui colidiria com os valores das barras
        label: { show: false } } : undefined,
    })),
  }, true);
}

export function stripPlot(id, groups, { unit = 'h', mark } = {}) {
  // pontos (antecedência por evento) com leve deslocamento vertical; um grupo por linha
  const c = chart(id);
  if (!c) return;
  const data = [];
  groups.forEach((g, gi) => g.values.forEach((v, k) => data.push({ value: [v, gi + ((k % 5) - 2) * 0.07], itemStyle: { color: g.color } })));
  c.setOption({
    animation: false,
    grid: { left: 130, right: 20, top: 26, bottom: 30 },
    tooltip: { backgroundColor: '#27211a', borderColor: 'rgba(255,255,255,0.14)', textStyle: { color: C.ink, fontSize: 12 },
      formatter: (p) => `${groups[Math.round(p.value[1])].name}: <b>${fmtNum(p.value[0], 0)} ${unit}</b> de antecedência` },
    xAxis: axisVal('', { scale: false, min: (v) => Math.min(0, Math.floor(v.min / 24) * 24),
      axisLabel: { color: C.ink2, fontSize: 11, formatter: (v) => `${v} ${unit}` } }),
    // eixo de 1 em 1 a partir de -1: os rótulos caem exatamente em 0, 1, 2... (uma linha por grupo)
    yAxis: { type: 'value', min: -1, max: groups.length, interval: 1, splitLine: { show: false }, axisLine: { show: false },
      axisTick: { show: false }, axisLabel: { color: C.ink2, formatter: (v) => (groups[v] ? groups[v].name : '') } },
    series: [{ type: 'scatter', symbolSize: 9, data, itemStyle: { borderColor: C.surface, borderWidth: 1.5 },
      markLine: mark ? { symbol: 'none', silent: true, data: [{ xAxis: mark.x, name: mark.label }],
        lineStyle: { color: C.ink2, type: [4, 4] }, label: { color: C.ink2, position: 'end', formatter: (p) => p.name } } : undefined }],
  }, true);
}
