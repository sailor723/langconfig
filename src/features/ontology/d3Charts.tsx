/**
 * d3Charts — the comparison charts, drawn by D3 instead of hand-placed SVG.
 *
 * WHY D3 HERE AND NOT IN THE OTHER PANELS. The bar and stacked-bar panels are the ones a business
 * reader actually looks at, and hand-placed <rect>s cost three things that are exactly what makes a
 * chart feel finished:
 *
 *   · a real AXIS — nice ticks, gridlines, a zero baseline, compact number formatting;
 *   · MOTION — bars growing on first paint is not decoration: it tells the reader "this is a
 *     magnitude, not a label", and it lets a faded bar be re-read after a filter;
 *   · a TOOLTIP that can follow the pointer and hold more than one number.
 *
 * The rule from the rest of the board still holds: **this file computes no business value.** It
 * receives compiled rows, formats them, and lays them out. Every number it prints came from the
 * ontology; the only arithmetic here is pixel geometry.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
// 从子模块导入：`d3` 元包没有装，装的是 scale / axis / format / array（见 package.json）。
import { scaleLinear } from 'd3-scale';
import { format as d3format } from 'd3-format';
import { max as d3max } from 'd3-array';
import { pie as d3pie, arc as d3arc } from 'd3-shape';
import { scaleSequential } from 'd3-scale';
import { interpolateRgb } from 'd3-interpolate';
import { extent } from 'd3-array';
import { useLayoutTokens } from '../../components/layout2/tokens';
import { mono, DANGER, INFO, SUCCESS, VIOLET, WARN, CYAN } from './ui';
import type { ChartMetric } from './dashboardCharts';

interface BarDetail { metric: string; label?: string }

interface BarPanelProps {
  panel: {
    id?: string;
    metric?: string;
    stacked_by?: string;
    limit?: number;
    details?: BarDetail[];
    /** Set by the page: the metric's own compiled result. */
    results?: Record<string, ChartMetric>;
  };
  results: Record<string, ChartMetric>;
}

/** A compiled metric's rows, or [] — a refused metric reads as "no rows", never as zeros. */
function rowsOf(res: ChartMetric | undefined | null): Array<Array<string | number | boolean | null>> {
  if (!res || res.status !== 'ok') return [];
  return (res.rows || []) as Array<Array<string | number | boolean | null>>;
}

/** One declared group value by key (`metric` + 1 or 2 keys, "k1|k2", case-insensitive). */
function valueOf(res: ChartMetric | undefined | null, key: string): number | null {
  if (!res || res.status !== 'ok') return null;
  const want = key.toLowerCase().split('|').map(s => s.trim());
  for (const row of res.rows || []) {
    const ks = row.slice(0, -1).map(k => (k === null ? 'null' : String(k).toLowerCase()));
    if (ks.length === want.length && ks.every((k, i) => k === want[i])) return row[row.length - 1] as number;
  }
  return null;
}

const fmt = (v: number | null | undefined, unit?: string | null): string => {
  if (v === null || v === undefined || Number.isNaN(v)) return '—';
  const n = Number(v);
  const pct = unit && (unit.includes('percent') || unit.includes('百分比') || unit.includes('%'));
  if (pct) return `${d3format(',.1f')(n)}%`;
  if (unit && (unit.includes('RMB') || unit.includes('元'))) return d3format(',.0f')(n);
  if (Math.abs(n) >= 1000) return d3format(',.1f')(n);
  if (Math.abs(n - Math.round(n)) < 1e-9) return d3format(',')(n);
  return d3format(',.1f')(n);
};

const PALETTE = [CYAN, VIOLET, INFO, WARN, SUCCESS, DANGER];

export function BarPanel({ panel, results }: BarPanelProps) {
  const t = useLayoutTokens();
  const host = useRef<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(560);
  const [picked, setPicked] = useState<string | null>(null);
  const [hover, setHover] = useState<{ key: string; x: number; y: number } | null>(null);

  const res = panel.results?.[panel.metric || ''] || results[panel.metric || ''];
  const stacked = panel.stacked_by ? (panel.results?.[panel.stacked_by] || results[panel.stacked_by]) : null;

  const rows = useMemo(() => {
    // A STACKED PANEL NEEDS TWO METRICS, NOT ONE. The bar's height is the TOTAL (a one-key metric);
    // the segments are the SPLIT (a two-key metric). When both were the same two-key metric, the
    // height lookup read `row[1]` — which is the SECOND KEY ("批 1"), not a number — so `Number()`
    // produced NaN, the scale collapsed, and every bar overflowed its box. Measured 2026-12-10 on
    // cream_pilot. When a board only declares the two-key metric, the totals are summed from the
    // segments here and the panel SAYS SO, because that sum is arithmetic this file is not keen on.
    const resRows = rowsOf(res);
    const twoKey = (res?.keys || 0) >= 2;
    const segs = new Map<string, Array<[string, number]>>();
    for (const r of rowsOf(stacked)) {
      const list = segs.get(String(r[0])) || [];
      list.push([String(r[1]), Number(r[2])]);
      segs.set(String(r[0]), list);
    }
    const derived = new Map<string, number>();
    if (twoKey) {
      for (const [k, list] of segs) derived.set(k, list.reduce((a, b) => a + b[1], 0));
    }
    const base = (twoKey
      ? Array.from(derived, ([key, value]) => ({ key, value }))
      : resRows.map(r => ({ key: String(r[0]), value: Number(r[1]) }))
    ).slice(0, panel.limit || 12);
    const segNames = Array.from(new Set(Array.from(segs.values()).flat().map(s => s[0])));
    return { base, segs, segNames, total: twoKey ? derived.size : resRows.length, derivedTotal: twoKey };
  }, [res, stacked, panel.limit]);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const measure = () => setWidth(Math.max(320, el.clientWidth));
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const LABEL_W = Math.min(210, Math.max(120, Math.round(width * 0.34)));
  const VALUE_W = 86;
  const TOP = 24;          // room for the axis
  const ROW = 26;
  const BAR_H = 15;
  const plotW = Math.max(40, width - LABEL_W - VALUE_W);
  const height = TOP + rows.base.length * ROW + 8;

  const max = d3max(rows.base, d => d.value) || 1;
  const x = scaleLinear().domain([0, max]).range([0, plotW]);
  const ticks = x.ticks(Math.max(2, Math.min(5, Math.floor(plotW / 110))));

  const detailsFor = (key: string) => (panel.details || []).map(ref => {
    const r = panel.results?.[ref.metric] || results[ref.metric];
    if (!r || r.status !== 'ok') return null;
    const v = valueOf(r, key);
    if (v === null) return null;
    return { label: ref.label || r.label || ref.metric, text: fmt(v, r.unit) };
  }).filter(Boolean) as Array<{ label: string; text: string }>;

  const unit = res?.unit || null;
  const gradId = `bar-grad-${panel.id || 'x'}`;

  return (
    <div ref={host} style={{ position: 'relative' }}>
      <svg width={width} height={height} role="img" style={{ display: 'block', overflow: 'visible' }}>
        <defs>
          <linearGradient id={gradId} x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stopColor={CYAN} stopOpacity={0.95} />
            <stop offset="100%" stopColor={INFO} stopOpacity={0.72} />
          </linearGradient>
        </defs>

        {/* gridlines + axis: a bar without a scale is a coloured rectangle */}
        <g transform={`translate(${LABEL_W},0)`}>
          {ticks.map(tk => (
            <g key={tk}>
              <line x1={x(tk)} x2={x(tk)} y1={TOP - 8} y2={height - 6}
                    stroke={t.border} strokeDasharray="2 3" strokeOpacity={0.6} />
              <text x={x(tk)} y={TOP - 12} fontSize={9} textAnchor="middle" fill={t.textDim}>
                {fmt(tk, unit)}
              </text>
            </g>
          ))}
        </g>

        {rows.base.map((d, i) => {
          const y = TOP + i * ROW;
          const active = picked === d.key;
          const dim = picked !== null && !active;
          const parts = rows.segs.get(d.key) || [];
          return (
            <g key={d.key}
               onMouseEnter={e => setHover({ key: d.key, x: e.nativeEvent.offsetX, y: e.nativeEvent.offsetY })}
               onMouseMove={e => setHover({ key: d.key, x: e.nativeEvent.offsetX, y: e.nativeEvent.offsetY })}
               onMouseLeave={() => setHover(null)}
               onClick={() => setPicked(active ? null : d.key)}
               style={{ cursor: 'pointer', opacity: dim ? 0.45 : 1, transition: 'opacity .18s ease' }}>
              <title>{`${d.key}：${fmt(d.value, unit)}`}</title>
              <rect x={0} y={y} width={width} height={ROW} fill={active ? `${CYAN}12` : 'transparent'} rx={4} />
              <text x={6} y={y + BAR_H / 2 + 8} fontSize={10.5} fill={active ? t.textPrimary : t.textMuted}>
                {d.key.length > 24 ? d.key.slice(0, 23) + '…' : d.key}
              </text>
              {parts.length ? (() => {
                let acc = 0;
                return parts.map(([seg, v], si) => {
                  const x0 = LABEL_W + x(acc);
                  const w = Math.max(1.5, x(v + acc) - x(acc));
                  acc += v;
                  return (
                    <rect key={si} x={x0} y={y + (ROW - BAR_H) / 2} width={w} height={BAR_H}
                          fill={PALETTE[rows.segNames.indexOf(seg) % PALETTE.length]}
                          rx={si === parts.length - 1 ? 4 : 0}
                          style={{ transition: 'width .55s cubic-bezier(.2,.8,.2,1)' }} />
                  );
                });
              })() : (
                <rect x={LABEL_W} y={y + (ROW - BAR_H) / 2} width={Math.max(2, x(d.value))} height={BAR_H}
                      fill={`url(#${gradId})`} rx={4}
                      style={{ transition: 'width .55s cubic-bezier(.2,.8,.2,1)' }} />
              )}
              <text x={width - 6} y={y + BAR_H / 2 + 8} fontSize={10.5} textAnchor="end"
                    fill={active ? t.textPrimary : t.textMuted} style={mono}>
                {fmt(d.value, unit)}
              </text>
            </g>
          );
        })}
      </svg>

      {rows.derivedTotal && (
        <div style={{ fontSize: 10, color: WARN, marginTop: 2 }}>
          柱高由段高相加得到（面板未声明独立的合计指标）。补一个一维指标作 metric 更稳。
        </div>
      )}
      {rows.total > rows.base.length && (
        <div style={{ fontSize: 10, color: t.textMuted, marginTop: 2 }}>
          只画前 {rows.base.length} 名（共 {rows.total} 个分组，其余未画）
        </div>
      )}

      {rows.segNames.length > 0 && (
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginTop: 5, alignItems: 'center' }}>
          {rows.segNames.map((s, i) => (
            <span key={s} style={{ fontSize: 10, color: t.textMuted }}>
              <span style={{ display: 'inline-block', width: 8, height: 8, borderRadius: 2,
                             background: PALETTE[i % PALETTE.length], marginRight: 4 }} />
              {s}
            </span>
          ))}
          <span style={{ fontSize: 10, color: t.textDim }}>柱高 = 合计，段高 = 构成</span>
        </div>
      )}

      {/* pointer tooltip: follows the row and carries every declared detail metric */}
      {hover && (() => {
        const d = rows.base.find(r => r.key === hover.key);
        if (!d) return null;
        const extra = detailsFor(d.key);
        return (
          <div style={{
            position: 'absolute', left: Math.min(hover.x + 14, width - 200), top: hover.y + 16,
            zIndex: 20, pointerEvents: 'none', minWidth: 150,
            background: t.bgDropdown || t.bgContent, color: t.textPrimary,
            border: `1px solid ${t.border}`, borderRadius: 8, padding: '8px 10px',
            boxShadow: '0 8px 24px rgba(0,0,0,.28)', fontSize: 11, lineHeight: 1.55,
          }}>
            <div style={{ fontWeight: 600 }}>{d.key}</div>
            <div style={{ ...mono, color: t.textPrimary }}>
              {res?.label || panel.metric} <b>{fmt(d.value, unit)}</b>
            </div>
            {extra.map(e => (
              <div key={e.label} style={{ color: t.textMuted, ...mono }}>
                {e.label} <b style={{ color: t.textPrimary }}>{e.text}</b>
              </div>
            ))}
          </div>
        );
      })()}

      {picked && (() => {
        const d = rows.base.find(r => r.key === picked);
        if (!d) return null;
        const extra = detailsFor(picked);
        return (
          <div style={{ marginTop: 8, padding: 9, borderRadius: 8, border: `1px solid ${t.border}`,
                        background: `${CYAN}0d` }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
              <div style={{ fontSize: 11.5, fontWeight: 600 }}>{picked}</div>
              <button onClick={() => setPicked(null)}
                      style={{ border: 'none', background: 'transparent', cursor: 'pointer',
                               fontSize: 11, color: t.textMuted }}>收起</button>
            </div>
            <div style={{ fontSize: 11, ...mono, marginTop: 3 }}>
              {(res?.label || panel.metric)} {fmt(d.value, unit)}
            </div>
            {extra.length > 0 && (
              <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', marginTop: 5 }}>
                {extra.map(e => (
                  <span key={e.label} style={{ fontSize: 10.5, color: t.textMuted }}>
                    {e.label} <b style={{ color: t.textPrimary, ...mono }}>{e.text}</b>
                  </span>
                ))}
              </div>
            )}
          </div>
        );
      })()}
    </div>
  );
}

// ── Donut（占比）───────────────────────────────────────────────────────────────────────────────
//
// WHEN A PIE IS THE RIGHT CHART, AND ONLY THEN: one dimension, parts of a WHOLE, and the number of
// parts small enough to compare angles. A pie of twenty categories is a legend with extra steps —
// that is what the bar chart is for. So this panel refuses silently-unreadable input by name: it
// draws at most eight arcs and says how many it folded into 「其余」, and it prints the percentage on
// every slice because the whole point of a pie is the share, not the arc.
//
// The centre carries the total, which is the one number a pie cannot show by itself.
export function DonutPanel({ panel, results }: BarPanelProps) {
  const t = useLayoutTokens();
  const host = useRef<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(320);
  const [picked, setPicked] = useState<string | null>(null);

  const res = panel.results?.[panel.metric || ''] || results[panel.metric || ''];
  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const measure = () => setWidth(Math.max(220, el.clientWidth));
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const all = rowsOf(res).map(r => ({ key: String(r[0]), value: Number(r[1]) }))
    .filter(d => d.value > 0);
  if (!all.length) return <div style={{ fontSize: 12, color: t.textMuted }}>没有可画的行。</div>;

  const MAX = 8;
  const head = all.slice(0, MAX);
  const rest = all.slice(MAX);
  const slices = rest.length
    ? [...head, { key: `其余 ${rest.length} 组`, value: rest.reduce((a, b) => a + b.value, 0) }]
    : head;
  const total = slices.reduce((a, b) => a + b.value, 0) || 1;

  const size = Math.min(width, 260);
  const R = size / 2;
  const inner = R * 0.58;
  const layout = d3pie<(typeof slices)[number]>().value(d => d.value).sort(null)(slices);
  const arcGen = d3arc<d3.PieArcDatum<(typeof slices)[number]>>().innerRadius(inner).outerRadius(R);
  const unit = res?.unit || null;

  return (
    <div ref={host}>
      <div style={{ display: 'flex', gap: 14, alignItems: 'center', flexWrap: 'wrap' }}>
        <svg width={size} height={size} role="img" style={{ flex: 'none' }}>
          <g transform={`translate(${R},${R})`}>
            {layout.map((a, i) => {
              const active = picked === a.data.key;
              const dim = picked !== null && !active;
              return (
                <path key={a.data.key}
                      d={arcGen(a) || ''}
                      fill={PALETTE[i % PALETTE.length]}
                      opacity={dim ? 0.35 : 0.92}
                      stroke={active ? t.textPrimary : 'none'}
                      strokeWidth={active ? 1.6 : 0}
                      style={{ cursor: 'pointer', transition: 'opacity .18s ease' }}
                      onMouseEnter={() => setPicked(a.data.key)}
                      onMouseLeave={() => setPicked(null)}>
                  <title>{`${a.data.key}：${fmt(a.data.value, unit)}（${d3format('.1%')(a.data.value / total)}）`}</title>
                </path>
              );
            })}
            <text x={0} y={-2} textAnchor="middle" fontSize={15} fontWeight={600} fill={t.textPrimary} style={mono}>
              {fmt(total, unit)}
            </text>
            <text x={0} y={14} textAnchor="middle" fontSize={9.5} fill={t.textDim}>
              合计
            </text>
          </g>
        </svg>
        <div style={{ display: 'grid', gap: 3, minWidth: 150, flex: 1 }}>
          {slices.map((s, i) => {
            const share = s.value / total;
            const active = picked === s.key;
            return (
              <div key={s.key}
                   onMouseEnter={() => setPicked(s.key)}
                   onMouseLeave={() => setPicked(null)}
                   style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 10.5,
                            color: active ? t.textPrimary : t.textMuted, cursor: 'default' }}>
                <span style={{ width: 8, height: 8, borderRadius: 2, flex: 'none',
                               background: PALETTE[i % PALETTE.length] }} />
                <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {s.key}
                </span>
                <span style={{ ...mono, color: t.textPrimary }}>{d3format('.1%')(share)}</span>
              </div>
            );
          })}
        </div>
      </div>
      <div style={{ fontSize: 10, color: t.textDim, marginTop: 4 }}>
        片数上限 {MAX}：超出的折成「其余」，因为超过这个数比角度就不如比长度（用柱状图）。
      </div>
    </div>
  );
}

// ── Map（区域瓦片地图 / tile choropleth）──────────────────────────────────────────────────────
//
// WHY TILES AND NOT A GEO OUTLINE. A shaded map is only honest if the shapes are real. This repo has
// no China province GeoJSON, and a hand-traced outline would be a picture of a map, not a map — the
// reader would read borders that mean nothing. A TILE map keeps the one thing a shading map is for
// (どこが高い/低い, at a glance) and drops the thing we cannot supply (geometry): regions sit in a
// grid near their real relative position, each tile carries its own value, and the colour scale is
// declared from the data's own extent.
//
// The declaration owns the arrangement — `tiles: {"华东": [row, col]}` — because an approximation is
// still a claim about geography, and a claim belongs in the declaration, not inside a component.
const DEFAULT_TILES: Record<string, [number, number]> = {
  "华北": [0, 2], "东北": [0, 3],
  "西北": [1, 1], "华中": [1, 2], "华东": [1, 3],
  "西南": [2, 1], "华南": [2, 2],
};

export function RegionMapPanel({ panel, results, tiles }: BarPanelProps & { tiles?: Record<string, [number, number]> }) {
  const t = useLayoutTokens();
  const [picked, setPicked] = useState<string | null>(null);
  const res = panel.results?.[panel.metric || ''] || results[panel.metric || ''];
  const rows = rowsOf(res).map(r => ({ key: String(r[0]), value: Number(r[1]) }));
  if (!rows.length) return <div style={{ fontSize: 12, color: t.textMuted }}>没有可画的行。</div>;

  const pos = { ...DEFAULT_TILES, ...(tiles || {}) };
  const unknown = rows.filter(r => !pos[r.key]).map(r => r.key);
  const vals = rows.map(r => r.value);
  const [lo, hi] = extent(vals) as [number, number];
  const colour = scaleSequential<string>(interpolateRgb('#e8f4f8', CYAN)).domain([lo ?? 0, hi ?? 1]);
  const unit = res?.unit || null;
  const maxRow = Math.max(...rows.map(r => pos[r.key]?.[0] ?? 0), 2);
  const maxCol = Math.max(...rows.map(r => pos[r.key]?.[1] ?? 0), 3);
  const CW = 96, CH = 68, GAP = 6;

  return (
    <div>
      <div style={{ display: 'grid', gap: GAP, width: (maxCol + 1) * (CW + GAP),
                    gridTemplateColumns: `repeat(${maxCol + 1}, ${CW}px)` }}>
        {Array.from({ length: (maxRow + 1) * (maxCol + 1) }).map((_, i) => {
          const r = Math.floor(i / (maxCol + 1)), c = i % (maxCol + 1);
          const hit = rows.find(x => pos[x.key]?.[0] === r && pos[x.key]?.[1] === c);
          if (!hit) return <div key={i} style={{ height: CH }} />;
          const active = picked === hit.key;
          return (
            <div key={i}
                 onMouseEnter={() => setPicked(hit.key)}
                 onMouseLeave={() => setPicked(null)}
                 title={`${hit.key}：${fmt(hit.value, unit)}`}
                 style={{
                   height: CH, borderRadius: 8, padding: '7px 8px', cursor: 'default',
                   background: colour(hit.value),
                   border: `1px solid ${active ? t.textPrimary : t.border}`,
                   display: 'flex', flexDirection: 'column', justifyContent: 'space-between',
                   transition: 'transform .15s ease, border-color .15s ease',
                   transform: active ? 'translateY(-2px)' : 'none',
                 }}>
              <div style={{ fontSize: 11, fontWeight: 600, color: '#0d3b45' }}>{hit.key}</div>
              <div style={{ fontSize: 12, ...mono, color: '#0d3b45', textAlign: 'right' }}>
                {fmt(hit.value, unit)}
              </div>
            </div>
          );
        })}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 8, fontSize: 10, color: t.textMuted }}>
        <span>{fmt(lo, unit)}</span>
        <span style={{ flex: 1, maxWidth: 160, height: 8, borderRadius: 4,
                       background: `linear-gradient(90deg, ${colour(lo ?? 0)}, ${colour(hi ?? 1)})` }} />
        <span>{fmt(hi, unit)}</span>
        <span style={{ color: t.textDim }}>色深 = 数值高（按本图数据自身的范围取色阶）</span>
      </div>
      {unknown.length > 0 && (
        <div style={{ fontSize: 10.5, color: DANGER, ...mono }}>
          这些区域没有排布位置，未画：{unknown.join(' · ')}（在声明的 tiles 里补上坐标即可）
        </div>
      )}
    </div>
  );
}
