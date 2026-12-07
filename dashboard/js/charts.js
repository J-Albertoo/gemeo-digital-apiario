// Gráficos (ECharts) seguindo as regras de visualização do projeto:
// linhas de 2 px, sem marcador fixo (só no hover), grade discreta, um único eixo Y por gráfico,
// legenda sempre que há >= 2 séries, tooltip com cruz em séries temporais, cores fixas por entidade.
export const C = {
  s1: '#338ced', s2: '#e76624', s3: '#00a888', s4: '#d28e05', s5: '#e24d8b', s6: '#0aac23',
  ink: '#f1ebe0', ink2: '#a89f90', ink3: '#7c7467', grid: '#2e2820', axis: '#4a4237', surface: '#1e1a14',
  good: '#0aac23', warning: '#fbb315', serious: '#f18a59', critical: '#dc3c3d', honey: '#e3a32b',
};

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
    minInterval: span > 36 * 3600 * 1000 ? 24 * 3600 * 1000 : undefined,  // um rótulo por dia em janelas longas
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
