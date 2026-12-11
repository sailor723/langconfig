/**
 * OntologyDashboardPage — a dashboard that is a DECLARATION, rendered.
 *
 * Everything on this page comes from `GET /api/ontology/{key}/dashboard/panels`, which shells out to
 * the ontology's own compiler (`retail_graph/run_dashboard.py`). The page knows no metric name and
 * computes no rate: it reads `dashboard.json` (which panel, which declared metric, cut by what) and
 * draws what came back. Consequences worth stating, because they are the design:
 *
 *  · a panel whose metric refuses renders as a REFUSAL, in place, naming the missing declaration —
 *    the holes are part of the dashboard, not an empty state;
 *  · every panel can show its compiled SQL, the guard's report and the estimated plan rows ("口径");
 *  · nothing is filtered client-side to look better. Clicking a value highlights it and copies a
 *    question the ontology can actually answer — per-value filtering is NOT declared yet, and the
 *    page says so instead of faking it.
 *
 * Two of the panels are custom on purpose (see `dashboard.json` → `why_custom`):
 *   1. merge_slope     — absolute volume and rates on ONE version axis; four generic panels would
 *                        hide that they move together;
 *   2. dispatch_review — the panel whose declaration does not exist yet: it shows what IS measurable
 *                        (on-time vs overload per vehicle) next to what is missing (:DispatchDecision).
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import type { ReactNode } from 'react';
import { AlertTriangle, ArrowRight, ArrowRightLeft, BarChart3, Boxes, Copy, MessageSquare, RefreshCw, Route, Sigma, Sparkles } from 'lucide-react';
import { useLayoutTokens } from '../components/layout2/tokens';
import { Btn, Card, Chip, Hero, PageShell, Section, mono, CYAN, DANGER, INFO, SUCCESS, VIOLET, WARN } from '../features/ontology/ui';
import { ontology, useOntology } from '../features/ontology/ontologyStore';
import DashboardChat from '../features/ontology/DashboardChat';
import { BubblePanel, ParallelPanel, SankeyPanel, TreemapPanel, type ChartMetric, FlowPanel } from '../features/ontology/dashboardCharts';
// 柱状 / 堆叠柱用 D3 画（scale + axis + 过渡），其余面板仍是轻量 React SVG。
import { BarPanel, DonutPanel, RegionMapPanel } from '../features/ontology/d3Charts';
import apiClient from '../lib/api-client';

// ── payload types (what run_dashboard.py returns) ─────────────────────────────────────────────
interface MetricResult {
  ok: boolean;
  metric: string;
  status: 'ok' | 'refused' | 'error' | 'missing_declaration';
  label?: string | null;
  unit?: string | null;
  grain?: string | null;
  keys?: number;
  time_bucket?: string | null;
  scale?: string | null;
  where?: string | null;
  columns?: string[];
  rows?: Array<Array<string | number | null>>;
  sql?: string;
  guard_notes?: string[];
  plan_rows?: number | null;
  refused?: string;
  ms?: number;
}
interface Panel {
  id: string;
  kind: 'kpi' | 'slope' | 'series' | 'ranked' | 'matrix' | 'composition' | 'hole'
      | 'bar' | 'table'   // emitted for a grouped metric declared `render: bar` / `table`
    | 'sankey' | 'bubble' | 'treemap' | 'parallel'
    | 'flow'    // boxes + arrows: a real flowchart, read left to right
    | 'stacked'  // one dimension, segmented by a second: 柱高=合计，段高=构成
    | 'donut'    // one dimension, parts of a whole: 占比
    | 'map';     // one dimension, shaded by value on a tile grid: 区域
  view?: string;
  title: string;
  question?: string;
  metric?: string;
  metrics?: string[];
  size_by?: string;
  sort?: 'asc' | 'desc';
  client_sort?: boolean;
  limit?: number;
  render?: string;
  marks?: string[];
  rows?: string;
  cols?: string;
  nodes?: Array<{ id: string; label: string }>;
  links?: Array<{ from: string; to: string; metric: string; key: string }>;
  x?: { dimension?: string; order?: string[] } | string;
  y?: string;
  size?: string;
  color?: string;
  color_labels?: Record<string, string>;
  allow_missing?: boolean;
  emit_filter?: { dimension: string; column?: string };
  filter_not_applicable?: string;
  /** 这张图服务方案第几节风险登记册里的哪几条（声明层给 id，图例在 payload.risks） */
  risks?: string[];
  row_label?: string;
  col_label?: string;
  null_label?: string;
  note?: string;
  expect?: string;
  why_custom?: string;
  ask_with?: string;
  requires?: string[];
  missing?: string;
  measurable_now?: { note?: string; metrics?: string[] };
  results: Record<string, MetricResult>;
  /** N lines on ONE axis (same scale only) — the multi-metric shape `run_dashboard`
   *  already supported and no renderer read. */
  series?: Array<{ metric: string; label?: string }> | null;
}
interface CockpitPage {
  label: string;
  file: string;
  note?: string;
}
interface DashboardPayload {
  /** Declared charts-per-line for this board (1 or 2). */
  columns?: number;
  /** A declared pointer to the companion board (e.g. ESG 合规 ↔ 项目经营). */
  see_also?: Array<{ key: string; label: string; why?: string }> | null;
  /** 风险登记册图例：id → 名称（来自看板声明） */
  risks?: Record<string, string>;
  ok: boolean;
  /** Fixed-layout pages this declaration promises (`dashboard.json` → pages). */
  pages?: CockpitPage[];
  title?: string;
  subtitle?: string;
  events?: Array<{ id: string; at: string; label: string; note?: string; metric?: string }>;
  kpis?: Array<{ metric: string; note?: string; result: MetricResult | null }>;
  panels?: Panel[];
  holes?: Array<{ metric: string; label?: string; status: string; reason?: string; why?: string; matches_declaration?: boolean }>;
  refused?: Array<{ metric: string; label?: string; refused?: string }>;
  metrics?: Record<string, MetricResult>;
  filters?: Record<string, string>;
  value_sets?: Record<string, Array<string | number | boolean | null>>;
  briefing?: {
    headline: string;
    headline_problems: string[];
    claims: Array<{
      id: string; text?: string; rendered: string; note?: string;
      resolvable: boolean; problems: string[];
      verdict?: 'red' | 'green' | null; verdict_by?: string | null; verdict_text?: string | null;
    }>;
    cannot_see: string[];
    next: string;
    policy: Array<{
      id: string; label: string; metric: string; op: string; value: number;
      current: number | null; unit?: string | null; current_text: string;
      breached: boolean; assumed?: boolean; confirmed?: boolean; why?: string; status: string;
    }>;
    verdict: { level: 'red' | 'green'; breaches: string[]; unconfirmed: string[] };
    resolvable: boolean;
    /** A declared `briefing.table`: rows come from a compiled metric, never typed into prose. */
    table?: BriefingTable | null;
    /** The list form: a board may enumerate more than one set in the opening. */
    tables?: BriefingTable[] | null;
    /** A declared `briefing.flow`: the same sankey shape a panel uses, rendered in the opening. */
    flow?: (Panel & { results: Record<string, ChartMetric> }) | null;
  };
  declaration_stale?: boolean;
  elapsed_ms?: number;
  cached?: boolean;
  error?: string;
}

// ── formatting: the ONLY arithmetic on this page is presentation ──────────────────────────────
function fmt(v: number | null | undefined, unit?: string | null): string {
  if (v === null || v === undefined) return '—';
  const n = Number(v);
  if (unit === 'ratio') return `${(n * 100).toFixed(1)}%`;
  if (unit === 'money') return `¥${n.toLocaleString('zh-CN', { maximumFractionDigits: 2 })}`;
  if (unit === 'km') return n.toLocaleString('zh-CN', { maximumFractionDigits: 0 });
  if (Math.abs(n - Math.round(n)) < 1e-9) return n.toLocaleString('zh-CN', { maximumFractionDigits: 0 });
  if (Math.abs(n) >= 1000) return n.toLocaleString('zh-CN', { maximumFractionDigits: 0 });
  if (Math.abs(n) >= 10) return n.toFixed(1);
  return n.toFixed(2);
}
const keyLabel = (k: string | number | null, nullLabel?: string) =>
  k === null || k === undefined ? (nullLabel || '（未判定）') : String(k);

function rowsOf(res: MetricResult | null | undefined): Array<Array<string | number | null>> {
  return (res?.rows as Array<Array<string | number | null>>) || [];
}

// ── the frame every panel shares: question, status, and a "口径" drawer ──────────────────────
function PanelFrame({
  panel, children, tone, riskLegend = {},
}: { panel: Panel; children: React.ReactNode; tone?: string; riskLegend?: Record<string, string> }) {
  const t = useLayoutTokens();
  const [open, setOpen] = useState(false);
  const res = panel.results?.[panel.metric || (panel.metrics || [])[0] || ''];
  const refused = res && res.status !== 'ok';
  return (
    <Card style={{ padding: 16, display: 'flex', flexDirection: 'column', gap: 10, minHeight: 0 }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
        <span style={{ fontSize: 13.5, fontWeight: 700, color: t.textPrimary }}>{panel.title}</span>
        {panel.view === 'custom' && <Chip colour={VIOLET}>定制</Chip>}
        {panel.kind === 'hole' && <Chip colour={DANGER}>空洞</Chip>}
        {(panel.risks || []).map(rid => (
          <span key={rid} title={riskLegend[rid] || rid}
                style={{ fontSize: 10, color: WARN, border: `1px solid ${WARN}55`, borderRadius: 999,
                         padding: '0 6px', lineHeight: '16px', cursor: 'help' }}>
            {rid}
          </span>
        ))}
        {/* a view that cannot be cut says so on the card; a filtered board must never look uniformly
            filtered when one block is not */}
        {panel.filter_not_applicable && (
          <span title={panel.filter_not_applicable}
            style={{ fontSize: 10, color: WARN, border: `1px solid ${WARN}55`, borderRadius: 999,
                     padding: '0 6px', lineHeight: '16px' }}>
            不适用筛选
          </span>
        )}
        <button
          onClick={() => setOpen(!open)}
          title="数据来源：这个数从哪批记录来、按什么条件筛、怎么算出来"
          style={{
            marginLeft: 'auto', border: 'none', background: 'transparent', cursor: 'pointer',
            fontSize: 11, color: t.textMuted, padding: 0,
          }}
        >
          数据来源{open ? ' ▲' : ' ▼'}
        </button>
      </div>
      {panel.question && (
        <div style={{ fontSize: 11.5, color: t.textMuted, lineHeight: 1.5 }}>{panel.question}</div>
      )}
      {refused ? (
        <div style={{ fontSize: 12, color: DANGER, lineHeight: 1.6 }}>
          <AlertTriangle size={13} style={{ verticalAlign: -2, marginRight: 4 }} />
          {res?.status === 'missing_declaration' ? '未声明' : '拒绝回答'}：{res?.refused}
        </div>
      ) : (
        <div style={{ flex: 1, minHeight: 0 }}>{children}</div>
      )}
      {open && (
        <div style={{ borderTop: `1px solid ${t.border}`, paddingTop: 8, display: 'grid', gap: 6 }}>
          <div style={{ fontSize: 10.5, color: t.textDim, ...mono }}>
            内部编号 {res?.metric} · 取数耗时 {res?.ms} 毫秒
            {res?.plan_rows != null && ` · 单次最多扫 ${res.plan_rows} 行`}
          </div>
          {res?.sql && (
            <pre style={{
              margin: 0, padding: 8, borderRadius: 6, background: `${t.border}33`,
              fontSize: 10.5, lineHeight: 1.45, color: t.textMuted, overflowX: 'auto',
              whiteSpace: 'pre-wrap', maxHeight: 160, ...mono,
            }}>{res.sql}</pre>
          )}
          {(res?.guard_notes || []).map((n, i) => (
            <div key={i} style={{ fontSize: 10.5, color: WARN, ...mono }}>取数限额 · {n}</div>
          ))}
          {panel.note && <div style={{ fontSize: 11, color: t.textMuted, lineHeight: 1.5 }}>{panel.note}</div>}
        </div>
      )}
      {tone && <div style={{ height: 2, background: `${tone}66`, borderRadius: 2 }} />}
    </Card>
  );
}

// ── the opening assessment ──────────────────────────────────────────────────────────────────
// Every number in these sentences came from a compiled value (D7 refuses a hand-typed one), and the
// red/green comes from a declared policy whose thresholds are marked as assumptions until a human
// confirms them. The "cannot see" list is part of the assessment, not a footnote.
function BriefingBlock({ briefing }: { briefing: NonNullable<DashboardPayload['briefing']> }) {
  const t = useLayoutTokens();
  const [openWhy, setOpenWhy] = useState(false);
  const red = briefing.verdict.level === 'red';
  const head = red ? DANGER : SUCCESS;
  return (
    <Card style={{ marginBottom: 18, borderColor: `${head}55`, padding: 16 }}>
      <div style={{ display: 'flex', gap: 12, alignItems: 'flex-start' }}>
        <div style={{
          flex: 'none', padding: '3px 10px', borderRadius: 999, fontSize: 11.5, fontWeight: 700,
          color: head, background: `${head}18`, border: `1px solid ${head}55`,
        }}>
          {red ? '需要处理' : '正常'}
        </div>
        <div style={{ minWidth: 0, flex: 1 }}>
          <div style={{ fontSize: 13.5, lineHeight: 1.7, color: t.textPrimary, fontWeight: 600 }}>
            {briefing.headline}
          </div>
          {briefing.headline_problems.length > 0 && (
            <div style={{ fontSize: 11, color: DANGER, marginTop: 4, ...mono }}>
              有结论算不出来：{briefing.headline_problems.join(' · ')}
            </div>
          )}
          {/* The opening ARGUMENT can be a shape. A funnel (8 → 7 → 5 → 3) says in one picture what
              prose needs a sentence per transition to say — and conserves, which sentences do not.
              Same component and same declaration shape as a panel: one renderer, one set of rules. */}
          {briefing.flow && (
            <div style={{ marginTop: 12 }}>
              {(briefing.flow.kind === 'sankey'
                ? <SankeyPanel panel={briefing.flow} results={briefing.flow.results} />
                : <FlowPanel panel={briefing.flow} results={briefing.flow.results} />)}
            </div>
          )}

          {/* A declared table: the briefing's prose can state one number, but it cannot enumerate a
              SET. When the opening assessment has to show every member of a set ("these 8 policy
              requirements, and what happened to each"), the rows come from a compiled metric —
              never from numbers typed into the sentence. */}
          {/* A declared table: the briefing's prose can state one number, but it cannot enumerate a
              SET. When the opening assessment has to show every member of a set ("these policy
              requirements, and what happened to each"), the rows come from a compiled metric —
              never from numbers typed into the sentence. `tables` is the list form; a lone `table`
              is its one-entry form, so both shapes render. */}
          {(briefing.tables?.length ? briefing.tables : briefing.table ? [briefing.table] : []).map(tb => (
            <BriefingTableBlock key={tb.metric} table={tb} />
          ))}

          <div style={{ display: 'grid', gap: 6, marginTop: 10 }}>
            {briefing.claims.map(c => (
              <div key={c.id} style={{ display: 'flex', gap: 8, alignItems: 'flex-start' }}>
                <span style={{
                  flex: 'none', width: 6, height: 6, borderRadius: 3, marginTop: 6,
                  background: c.verdict === 'red' ? DANGER : c.verdict === 'green' ? SUCCESS : t.textDim,
                }} title={c.verdict_text || undefined} />
                <div style={{ minWidth: 0 }}>
                  <span style={{
                    fontSize: 11.5, lineHeight: 1.65,
                    color: c.resolvable ? t.textPrimary : DANGER,
                  }}>
                    {c.rendered}
                  </span>
                  {c.note && (
                    <span style={{ fontSize: 10.5, color: t.textDim }}>　{c.note}</span>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* the thresholds: visible, and labelled when they are OUR assumption rather than the
          business's decision */}
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 12 }}>
        {briefing.policy.map(pol => (
          <span key={pol.id} title={pol.why || ''} style={{
            display: 'inline-flex', gap: 5, alignItems: 'center', fontSize: 10.5, ...mono,
            padding: '2px 8px', borderRadius: 999,
            border: `1px solid ${pol.breached ? DANGER : t.border}55`,
            background: pol.breached ? `${DANGER}12` : 'transparent',
            color: pol.breached ? DANGER : t.textMuted,
          }}>
            {pol.label} {pol.op} {fmt(pol.value, pol.unit === 'ratio' ? 'ratio' : pol.unit)}
            <span style={{ color: t.textDim }}>现在 {pol.current_text}</span>
            {pol.assumed && !pol.confirmed && <span style={{ color: WARN }}>假设</span>}
          </span>
        ))}
      </div>

      <div style={{ marginTop: 10, borderTop: `1px solid ${t.border}`, paddingTop: 8 }}>
        <button
          onClick={() => setOpenWhy(!openWhy)}
          style={{ border: 'none', background: 'transparent', padding: 0, cursor: 'pointer',
                   fontSize: 11, color: t.textMuted }}
        >
          这个看板看不见什么{openWhy ? ' ▲' : ' ▼'}
        </button>
        {openWhy && (
          <ul style={{ margin: '6px 0 0', paddingLeft: 16, fontSize: 11, color: t.textMuted, lineHeight: 1.7 }}>
            {briefing.cannot_see.map((item, i) => <li key={i}>{item}</li>)}
          </ul>
        )}
        <div style={{ fontSize: 11, color: t.textMuted, lineHeight: 1.7, marginTop: 6 }}>
          <span style={{ color: t.textPrimary, fontWeight: 600 }}>下一步　</span>{briefing.next}
        </div>
      </div>
    </Card>
  );
}

// ── KPI ─────────────────────────────────────────────────────────────────────────────────────
function KpiStrip({ kpis }: { kpis: NonNullable<DashboardPayload['kpis']> }) {
  const t = useLayoutTokens();
  // A kpi may declare `group`. Cards then render in TITLED BLOCKS of consecutive cards sharing a
  // group, in declaration order — the page never sorts and never invents a group. A board whose
  // cards answer different questions (per-policy verdicts vs workforce coverage vs ESG scope) is
  // unreadable as one flat row of thirteen equally-weighted numbers: the reader cannot tell which
  // numbers belong together, and every card looks as important as every other.
  const blocks: Array<{ group?: string; items: NonNullable<DashboardPayload['kpis']> }> = [];
  for (const k of kpis) {
    const g = (k as { group?: string }).group;
    if (!blocks.length || blocks[blocks.length - 1].group !== g) blocks.push({ group: g, items: [] });
    blocks[blocks.length - 1].items.push(k);
  }
  const gridStyle = { display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(180px, 1fr))', gap: 10 } as const;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {blocks.map((b, bi) => (
        <div key={`${b.group ?? '_'}-${bi}`}>
          {b.group && (
            <div style={{ fontSize: 11.5, fontWeight: 600, color: t.textPrimary, marginBottom: 6, letterSpacing: 0.2 }}>
              {b.group}
            </div>
          )}
          <div style={gridStyle}>
      {b.items.map(k => {
        const r = k.result;
        const bad = r && r.status !== 'ok';
        return (
          <Card key={k.metric} style={{ padding: 12, opacity: bad ? 0.75 : 1 }}>
            <div style={{ fontSize: 10.5, color: t.textDim, textTransform: 'uppercase', letterSpacing: 0.4 }}>
              {r?.label || k.metric}
            </div>
            <div style={{ fontSize: 20, fontWeight: 700, color: bad ? DANGER : t.textPrimary, lineHeight: 1.3 }}>
              {bad ? '拒答' : fmt(rowsOf(r)[0]?.[0] as number, r?.unit)}
            </div>
            <div style={{ fontSize: 10.5, color: t.textMuted }}>{bad ? r?.refused?.slice(0, 46) : k.note}</div>
          </Card>
        );
      })}
          </div>
        </div>
      ))}
    </div>
  );
}

// ── custom view 1: the merge slope ──────────────────────────────────────────────────────────
function SlopePanel({ panel }: { panel: Panel }) {
  const t = useLayoutTokens();
  const order = (panel as Panel & { x?: { order?: string[] } }).x?.order || ['v1', 'v2'];
  const metrics = panel.metrics || [];
  const cells = metrics.map(name => {
    const res = panel.results[name];
    const byKey = new Map(rowsOf(res).map(r => [String(r[0]), Number(r[1])]));
    const a = byKey.get(order[0]);
    const b = byKey.get(order[1]);
    const delta = a != null && b != null && a !== 0 ? (b - a) / Math.abs(a) : null;
    return { name, res, a, b, delta };
  });
  return (
    <div style={{ display: 'grid', gap: 10 }}>
      <div style={{ display: 'grid', gridTemplateColumns: `140px 1fr 1fr 64px`, gap: 8, fontSize: 10.5, color: t.textDim }}>
        <span />
        <span>{order[0]}（并线前）</span>
        <span>{order[1]}（并线后）</span>
        <span style={{ textAlign: 'right' }}>变化</span>
      </div>
      {cells.map(({ name, res, a, b, delta }) => (
        <div key={name} style={{ display: 'grid', gridTemplateColumns: '140px 1fr 1fr 64px', gap: 8, alignItems: 'center' }}>
          <span style={{ fontSize: 11.5, color: t.textMuted }}>{res?.label || name}</span>
          <span style={{ fontSize: 15, fontWeight: 600, color: t.textPrimary, ...mono }}>{fmt(a, res?.unit)}</span>
          <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <ArrowRight size={13} color={t.textMuted} />
            <span style={{ fontSize: 15, fontWeight: 700, color: t.textPrimary, ...mono }}>{fmt(b, res?.unit)}</span>
          </span>
          <span style={{
            fontSize: 11.5, textAlign: 'right', fontWeight: 700, ...mono,
            color: delta == null ? t.textMuted : delta > 0.02 ? DANGER : delta < -0.02 ? SUCCESS : t.textMuted,
          }}>
            {delta == null ? '—' : `${delta > 0 ? '+' : ''}${(delta * 100).toFixed(0)}%`}
          </span>
        </div>
      ))}
      {(panel as Panel & { why_custom?: string }).why_custom && (
        <div style={{ fontSize: 10.5, color: t.textDim, lineHeight: 1.5, borderTop: `1px solid ${t.border}`, paddingTop: 8 }}>
          {(panel as Panel & { why_custom?: string }).why_custom}
        </div>
      )}
    </div>
  );
}

// ── generic: a time series (line or bars) with event markers ─────────────────────────────────
// A `series` panel has TWO legal shapes, and only the first one was ever drawn:
//
//   · `metric`  — one line (what every board used so far);
//   · `series: [{metric, label}]` — N lines on ONE axis, which the compiler and
//     `panel_metric_refs` already supported (`run_dashboard`) but no renderer read, so a board
//     declaring it drew a single line from `panel.metric || ''` → nothing at all.
//
// N lines only make sense when their values share a scale: two KPIs in DIFFERENT units must never be
// merged here (use two panels). The caller decides that; this renderer just refuses to invent one.
function SeriesPanel({ panel, events }: { panel: Panel; events: NonNullable<DashboardPayload['events']> }) {
  const t = useLayoutTokens();
  const multi = (panel.series || []).filter(s => s && s.metric);
  const series = multi.length
    ? multi.map(s => ({
        label: s.label || s.metric,
        res: panel.results[s.metric],
        rows: rowsOf(panel.results[s.metric]),
      })).filter((s): s is { label: string; res: Panel['results'][string]; rows: Array<Array<string | number | null>> } => s.rows.length > 0)
    : [];
  if (series.length) {
    const COLOURS = [CYAN, WARN, SUCCESS, VIOLET];
    const xs0 = series[0].rows.map(r => String(r[0]).slice(0, 10));
    const allVals = series.flatMap(s => s.rows.map(r => Number(r[1]))).filter(v => Number.isFinite(v));
    const max = Math.max(...allVals, 100) || 100;
    const min = Math.min(...allVals, 0);
    const W2 = 520, H2 = 150, pad2 = { l: 44, r: 8, t: 8, b: 30 };
    const x2 = (i: number, n: number) => pad2.l + (W2 - pad2.l - pad2.r) * (i / Math.max(1, n - 1));
    const y2 = (v: number) => pad2.t + (H2 - pad2.t - pad2.b) * (1 - (v - min) / (max - min || 1));
    return (
      <div>
        <svg viewBox={`0 0 ${W2} ${H2}`} width="100%" height={H2} role="img">
          <line x1={pad2.l} y1={H2 - pad2.b} x2={W2 - pad2.r} y2={H2 - pad2.b} stroke={t.border} />
          <text x={2} y={pad2.t + 8} fontSize={9} fill={t.textDim}>{Math.round(max)}</text>
          <text x={2} y={H2 - pad2.b} fontSize={9} fill={t.textDim}>{Math.round(min)}</text>
          {series.map((s, si) => (
            <g key={s.label}>
              <polyline fill="none" stroke={COLOURS[si % COLOURS.length]} strokeWidth={2}
                points={s.rows.map((r, i) => `${x2(i, s.rows.length)},${y2(Number(r[1]))}`).join(' ')} />
              {s.rows.map((r, i) => (
                <circle key={i} cx={x2(i, s.rows.length)} cy={y2(Number(r[1]))} r={2.2}
                  fill={COLOURS[si % COLOURS.length]} />
              ))}
            </g>
          ))}
          <text x={pad2.l} y={H2 - 12} fontSize={8.5} fill={t.textDim}>{xs0[0]}</text>
          <text x={W2 - pad2.r} y={H2 - 12} fontSize={8.5} fill={t.textDim} textAnchor="end">
            {xs0[xs0.length - 1]}
          </text>
          {series.map((s, si) => (
            <text key={`lg-${s.label}`} x={pad2.l + si * 190} y={H2 - 2} fontSize={9}
              fill={COLOURS[si % COLOURS.length]}>■ {s.label}</text>
          ))}
        </svg>
      </div>
    );
  }
  const res = panel.results[panel.metric || ''];
  const allRows = rowsOf(res);
  // A BAR CHART OF EVERY GROUP IS NOT A CHART. The compiler already returns rows in DESC order, so
  // a panel that declares `limit` can draw the top N and say how many it left out. Without this a
  // custs-by-customer bar panel drew 78 bars in 520px — technically correct, unreadable, which is
  // how "we have a bar chart" ends up being false. Only the COUNT is printed, never a re-summed
  // total: adding up displayed values in the browser is the arithmetic this repo refuses.
  const limit = panel.render === 'bar' ? (panel.limit || 0) : 0;
  const rows = limit > 0 ? allRows.slice(0, limit) : allRows;
  if (!rows.length) return <div style={{ fontSize: 12, color: t.textMuted }}>没有可画的行。</div>;
  const W = 520, H = 130, pad = { l: 44, r: 8, t: 8, b: 18 };
  const xs = rows.map(r => String(r[0]).slice(0, 10));
  const vals = rows.map(r => Number(r[1]));
  const max = Math.max(...vals, 0) || 1;
  const min = Math.min(...vals, 0);
  const step = (W - pad.l - pad.r) / Math.max(1, rows.length - (panel.render === 'bar' ? 0 : 1));
  const x = (i: number) => pad.l + (panel.render === 'bar' ? i * step + step / 2 : i * step);
  const y = (v: number) => pad.t + (H - pad.t - pad.b) * (1 - (v - min) / (max - min || 1));
  const marks = (panel.marks || []).map(id => events.find(e => e.id === id)).filter(Boolean) as NonNullable<DashboardPayload['events']>;
  const markX = (at: string) => {
    const day = at.slice(0, 10);
    let idx = xs.findIndex(d => d >= day);
    if (idx < 0) idx = xs.length - 1;
    return x(idx);
  };
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} role="img">
        <line x1={pad.l} y1={H - pad.b} x2={W - pad.r} y2={H - pad.b} stroke={t.border} />
        <text x={2} y={pad.t + 8} fontSize={9} fill={t.textDim}>{fmt(max, res?.unit)}</text>
        <text x={2} y={H - pad.b} fontSize={9} fill={t.textDim}>{fmt(min, res?.unit)}</text>
        {panel.render === 'bar'
          ? rows.map((_, i) => (
            <rect key={i} x={x(i) - Math.max(2, step * 0.32)} y={y(vals[i])}
              width={Math.max(4, step * 0.64)} height={Math.max(1, H - pad.b - y(vals[i]))}
              fill={`${CYAN}bb`} rx={2} />
          ))
          : (
            <polyline fill="none" stroke={CYAN} strokeWidth={2}
              points={rows.map((_, i) => `${x(i)},${y(vals[i])}`).join(' ')} />
          )}
        {panel.render !== 'bar' && rows.map((_, i) => (
          <circle key={i} cx={x(i)} cy={y(vals[i])} r={2.4} fill={CYAN} />
        ))}
        {marks.map(m => (
          <g key={m.id}>
            <line x1={markX(m.at)} y1={pad.t} x2={markX(m.at)} y2={H - pad.b} stroke={DANGER} strokeDasharray="3 3" strokeWidth={1} />
            <text x={markX(m.at) + 3} y={pad.t + 9} fontSize={8.5} fill={DANGER}>{m.label.split('：')[0]}</text>
          </g>
        ))}
        <text x={pad.l} y={H - 4} fontSize={8.5} fill={t.textDim}>{xs[0]}</text>
        <text x={W - pad.r} y={H - 4} fontSize={8.5} fill={t.textDim} textAnchor="end">{xs[xs.length - 1]}</text>
      </svg>
      {panel.expect && <div style={{ fontSize: 10.5, color: WARN, lineHeight: 1.5 }}>{panel.expect}      {limit > 0 && allRows.length > rows.length && (
        <div style={{ fontSize: 10, color: t.textMuted }}>
          只画前 {rows.length} 名（共 {allRows.length} 个分组，其余未画）
        </div>
      )}
</div>}
    </div>
  );
}

// ── generic: ranked dots (lollipop) — size = declared size_by, selection = highlight ─────────
type BriefingTable = {
  metric: string; label: string; status: string; unit?: string | null;
  key_columns?: number | null; columns: string[]; caption: string;
  rows: Array<Array<string | number | null>>; refused?: string | null;
  hide_value?: boolean;
};

/** One declared briefing table. Rows are a compiled metric's rows — nothing is authored here. */
function BriefingTableBlock({ table }: { table: BriefingTable }) {
  const t = useLayoutTokens();
  if (!table.rows.length) return null;
  return (
    <div style={{ marginTop: 12 }}>
      {table.caption && (
        <div style={{ fontSize: 11, color: t.textMuted, marginBottom: 5 }}>{table.caption}</div>
      )}
      <table style={{ borderCollapse: 'collapse', fontSize: 11, ...mono }}>
        <thead>
          <tr>
            {(table.columns.length
              ? table.columns
              : (table.rows[0] || []).map((_, i) => String(i + 1))
            ).map((h, i) => (
              <th key={i} style={{
                textAlign: i === (table.columns.length || 1) - 1 ? 'right' : 'left',
                padding: '4px 10px', borderBottom: `1px solid ${t.border}`,
                color: t.textMuted, fontWeight: 600,
              }}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((r, ri) => (
            <tr key={ri}>
              {(table.hide_value ? r.slice(0, -1) : r).map((cell, ci, arr) => (
                <td key={ci} style={{
                  padding: '3px 10px', borderBottom: `1px solid ${t.border}22`,
                  textAlign: ci === arr.length - 1 && !table.hide_value ? 'right' : 'left',
                  color: cell === '—' || cell === 0 || cell === '0' ? t.textDim : t.textPrimary,
                }}>{String(cell)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RankedPanel({
  panel, focus, onFocus, showAll, onToggleAll,
}: {
  panel: Panel; focus: string | null;
  onFocus: (key: string | null) => void; showAll: boolean; onToggleAll: () => void;
}) {
  const t = useLayoutTokens();
  const res = panel.results[panel.metric || ''];
  const sizes = panel.results[panel.size_by || ''];
  const sizeBy = new Map(rowsOf(sizes).map(r => [String(r[0]), Number(r[1])]));
  const all = rowsOf(res).map(r => ({ key: String(r[0]), value: Number(r[1]), size: sizeBy.get(String(r[0])) ?? 0 }));
  const sorted = panel.sort === 'asc'
    ? [...all].sort((a, b) => a.value - b.value)
    : [...all].sort((a, b) => b.value - a.value);
  const limit = panel.limit || 20;
  const shown = showAll ? sorted : sorted.slice(0, limit);
  const max = Math.max(...sorted.map(d => d.value), 0) || 1;
  const maxSize = Math.max(...sorted.map(d => d.size), 0) || 1;
  const W = 520, rowH = 16, H = shown.length * rowH + 8;
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={Math.min(H, 400)} role="img">
        {shown.map((d, i) => {
          const yy = 6 + i * rowH;
          const w = (W - 96) * (d.value / max);
          const active = focus === d.key;
          const dim = focus !== null && !active;
          return (
            <g key={d.key} onClick={() => onFocus(active ? null : d.key)} style={{ cursor: 'pointer' }}>
              <rect x={0} y={yy - 6} width={W} height={rowH} fill={active ? `${INFO}18` : 'transparent'} />
              <text x={2} y={yy + 2} fontSize={9.5}
                fill={dim ? t.textDim : active ? INFO : t.textMuted}>
                {d.key}
              </text>
              <line x1={70} y1={yy} x2={70 + w} y2={yy} stroke={active ? INFO : `${CYAN}88`} strokeWidth={active ? 2 : 1.4} />
              <circle cx={70 + w} cy={yy} r={2 + 5 * Math.sqrt(d.size / maxSize)} fill={active ? INFO : CYAN} opacity={dim ? 0.3 : 0.9} />
              <text x={W} y={yy + 2} fontSize={9} textAnchor="end" style={mono}
                fill={dim ? t.textDim : active ? INFO : t.textPrimary}>
                {fmt(d.value, res?.unit)}
              </text>
            </g>
          );
        })}
      </svg>
      {all.length > limit && (
        <button onClick={onToggleAll} style={{ border: 'none', background: 'transparent', color: t.textMuted, fontSize: 11, cursor: 'pointer', padding: 0 }}>
          {showAll ? `只看前 ${limit}` : `展开全部 ${all.length} 个`} · 点大小 = {panel.results[panel.size_by || '']?.label || panel.size_by}
        </button>
      )}
      {panel.client_sort && (
        <div style={{ fontSize: 10.5, color: WARN, lineHeight: 1.5 }}>
          口径按值 DESC 编译；这张图要看最低端，所以由前端重排（声明里写了 client_sort）。
        </div>
      )}
    </div>
  );
}

// ── generic: a 2-key matrix, sized by a declared count ──────────────────────────────────────
function MatrixPanel({ panel }: { panel: Panel }) {
  const t = useLayoutTokens();
  const res = panel.results[panel.metric || ''];
  const sizes = new Map(rowsOf(panel.results[panel.size_by || '']).map(r => [`${r[0]}|${r[1]}`, Number(r[2])]));
  const cells = rowsOf(res).map(r => ({ r: String(r[0]), c: String(r[1]), v: Number(r[2]), n: sizes.get(`${r[0]}|${r[1]}`) ?? 0 }));
  const rowKeys = [...new Set(cells.map(c => c.r))];
  const colKeys = [...new Set(cells.map(c => c.c))];
  const max = Math.max(...cells.map(c => c.v), 0) || 1;
  const min = Math.min(...cells.map(c => c.v), 0);
  return (
    <div style={{ display: 'grid', gridTemplateColumns: `72px repeat(${colKeys.length}, 1fr)`, gap: 6 }}>
      <span />
      {colKeys.map(c => <span key={c} style={{ fontSize: 10.5, color: t.textDim, textAlign: 'center' }}>{c}</span>)}
      {rowKeys.map(r => (
        <div key={r} style={{ display: 'contents' }}>
          <span style={{ fontSize: 11, color: t.textMuted }}>{r}</span>
          {colKeys.map(c => {
            const cell = cells.find(x => x.r === r && x.c === c);
            const share = cell ? (cell.v - min) / (max - min || 1) : 0;
            return (
              <div key={c} title={cell ? `${r} × ${c} = ${fmt(cell.v, res?.unit)}（${cell.n} 站）` : ''}
                style={{
                  borderRadius: 6, padding: '8px 4px', textAlign: 'center',
                  background: cell ? `${DANGER}${Math.round(18 + share * 110).toString(16).padStart(2, '0')}` : `${t.border}33`,
                }}>
                <div style={{ fontSize: 14, fontWeight: 700, color: t.textPrimary, ...mono }}>
                  {cell ? fmt(cell.v, res?.unit) : '—'}
                </div>
                <div style={{ fontSize: 9.5, color: t.textDim }}>{cell ? `${cell.n.toLocaleString()} 站` : ''}</div>
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
}

// ── generic: composition — the NULL group is a group, and it is labelled ─────────────────────
function CompositionPanel({ panel }: { panel: Panel }) {
  const t = useLayoutTokens();
  const res = panel.results[panel.metric || ''];
  const rows = rowsOf(res).map(r => ({
    key: keyLabel(r[0], panel.null_label), value: r[1] === null ? null : Number(r[1]),
  }));
  const total = rows.reduce((s, r) => s + (r.value || 0), 0) || 1;
  return (
    <div style={{ display: 'grid', gap: 8 }}>
      {rows.map(r => (
        <div key={r.key}>
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: t.textMuted }}>
            <span>{r.key}</span>
            <span style={mono}>{r.value === null ? '无金额（NULL，不是 0）' : fmt(r.value, res?.unit)}</span>
          </div>
          <div style={{ height: 8, borderRadius: 4, background: `${t.border}55`, marginTop: 3 }}>
            <div style={{
              height: 8, borderRadius: 4, width: `${Math.max(2, ((r.value || 0) / total) * 100)}%`,
              background: r.key === panel.null_label ? DANGER : CYAN,
            }} />
          </div>
        </div>
      ))}
      {panel.note && <div style={{ fontSize: 10.5, color: t.textDim, lineHeight: 1.5 }}>{panel.note}</div>}
    </div>
  );
}

// ── custom view 2: dispatch review — what is measurable next to what is missing ──────────────
function DispatchPanel({ panel, verbs }: {
  panel: Panel; verbs: Array<{ name: string; parameters: string[] }>;
}) {
  const t = useLayoutTokens();
  const ontime = new Map(rowsOf(panel.results['stopOnTimeRateByVehicle']).map(r => [String(r[0]), Number(r[1])]));
  const points = rowsOf(panel.results['overloadRateByVehicle'])
    .map(r => ({ key: String(r[0]), overload: Number(r[1]), ontime: ontime.get(String(r[0])) }))
    .filter(p => p.ontime !== undefined) as Array<{ key: string; overload: number; ontime: number }>;
  const W = 280, H = 170, pad = 26;
  const ox = (v: number) => pad + (W - pad * 2) * v;
  const oy = (v: number) => H - pad - (H - pad * 2) * v;
  return (
    <div style={{ display: 'grid', gap: 8 }}>
      <div style={{ fontSize: 11.5, color: DANGER, lineHeight: 1.6 }}>
        <AlertTriangle size={13} style={{ verticalAlign: -2, marginRight: 4 }} />
        {panel.missing}
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} role="img">
        <line x1={pad} y1={H - pad} x2={W - pad} y2={H - pad} stroke={t.border} />
        <line x1={pad} y1={pad} x2={pad} y2={H - pad} stroke={t.border} />
        {points.map(p => (
          <circle key={p.key} cx={ox(p.overload)} cy={oy(p.ontime)} r={2.6} fill={`${VIOLET}cc`}>
            <title>{p.key} · 超载率 {(p.overload * 100).toFixed(0)}% · 准时率 {(p.ontime * 100).toFixed(1)}%</title>
          </circle>
        ))}
        <text x={W / 2} y={H - 6} fontSize={9} fill={t.textDim} textAnchor="middle">超载率 →</text>
        <text x={6} y={pad} fontSize={9} fill={t.textDim}>准时率</text>
      </svg>
      <div style={{ fontSize: 10.5, color: t.textMuted, lineHeight: 1.5 }}>
        {panel.measurable_now?.note}
      </div>
      <div style={{
        borderTop: `1px solid ${t.border}`, paddingTop: 8, display: 'grid', gap: 4,
        fontSize: 10.5, color: t.textMuted, lineHeight: 1.55,
      }}>
        <span style={{ color: t.textPrimary, fontWeight: 700 }}>写回路径（已声明的动词）</span>
        {verbs.length === 0 ? (
          <span>这套数据没有开放写入动作 —— 所以决策记录只能由人工录入，而那正是不能接受的。</span>
        ) : verbs.map(v => (
          <div key={v.name} style={{ display: 'grid', gap: 2 }}>
            <span style={{ ...mono, color: CYAN }}>{v.name}</span>
            <span>参数：{(v.parameters || []).join(', ')}</span>
            <span>经 <span style={mono}>POST /api/ontology/{'{key}'}/actions/{v.name}</span> 执行：单事务 + audit_events 审计行；<span style={mono}>dry_run: true</span> 只报前置条件、不写。</span>
          </div>
        ))}
        <span style={{ color: WARN }}>
          还没有调度页把它当日常动作，所以覆盖率是 0 —— 缺的是录入入口，不是声明。
        </span>
      </div>
    </div>
  );
}

// ── the page ────────────────────────────────────────────────────────────────────────────────
/**
 * Two charts on a line — one when the window is too narrow for two readable panels.
 *
 * A `minmax(420px, 1fr)` grid answers "how many fit", not "how many should": on a wide screen it ran
 * to four, where each panel is too narrow to read its axis, and with the question dock open it
 * dropped to one. TWO is the shape a board is read in (a pair of panels is a comparison); the only
 * question left is whether there is room for two, so the answer is measured from the grid's own
 * width and never exceeds two.
 */
function useChartColumns(min = 1, max = 2) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [cols, setCols] = useState(2);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => {
      const w = el.clientWidth;
      // ~420 px is where a slope/matrix panel stops being readable; below ~820 px one column.
      // ~820 px is where two panels stop being readable side by side (a slope's date axis needs
      // roughly 400 px). Above it: two. Never three, never four.
      const want = w < 820 ? 1 : 2;
      setCols(Math.max(min, Math.min(max, want)));
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [min, max]);
  return { ref, cols };
}

export default function OntologyDashboardPage() {
  const t = useLayoutTokens();
  const navigate = useNavigate();
  const s = useOntology();
  // The dock on the right is this ontology's OWN question pipeline; it is closed until asked for,
  // so a reader who only wants the numbers gets the full width for panels.
  const [chatOpen, setChatOpen] = useState(false);
  /** Which declared cockpit page the embedded iframe shows (null = the declaration's first). */
  const [cockpitPage, setCockpitPage] = useState<string | null>(null);
  // HOW MANY CHARTS PER LINE IS A DECLARATION, not a breakpoint. A board whose panels are named
  // comparisons (「陈立群 · 华东」 next to 「黄嘉怡 · 华南」) needs the full width for the labels;
  // `"columns": 1` in dashboard.json says so. Default stays 2, so no other board changes shape.
  // The value arrives with the payload, so the hook is told about it after the first fetch.
  const [boardColumns, setBoardColumns] = useState(2);
  const grid = useChartColumns(1, boardColumns);
  const [data, setDataRaw] = useState<DashboardPayload | null>(null);
  // read the board's declared column count off the payload the moment it lands
  const setData = (next: DashboardPayload | null) => {
    setDataRaw(next);
    const declared = Number((next as unknown as { columns?: number })?.columns);
    if (declared >= 1 && declared <= 2) setBoardColumns(declared);
  };
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [focus, setFocus] = useState<{ panel: string; key: string } | null>(null);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  // ONE filter, one dimension, one value (v1). Clicking the same value clears it; clicking another
  // replaces it. The panels are RECOMPILED server-side under it — this page never re-weights a rate.
  const [filter, setFilter] = useState<{ dimension: string; value: string } | null>(null);
  const [copied, setCopied] = useState<string | null>(null);
  const [verbs, setVerbs] = useState<Array<{ name: string; parameters: string[]; kind?: string }>>([]);
  // THIS ontology's board, and only this one.
  //
  // The page used to fall back to `profiles.find(p => p.url === s.url)` and, when the open ontology had
  // no `dashboard.json`, offer buttons that switched to another ontology's board ("这些本体的看板已经
  // 写好：打开 clinic"). Reported from the deployment: opening retail's Dashboard showed a different
  // ontology's page. A board is a declaration; an ontology without one has no board, and the page says
  // so instead of borrowing one.
  const key = s.preset || null;

  const load = useCallback(async (refresh = false) => {
    if (!key) return;
    setLoading(true); setError(null);
    try {
      const qs = new URLSearchParams();
      if (refresh) qs.set('refresh', 'true');
      if (filter) qs.set('filter', `${filter.dimension}:${filter.value}`);
      const res: any = await apiClient.get(
        `/api/ontology/${encodeURIComponent(key)}/dashboard/panels${qs.toString() ? `?${qs}` : ''}`,
        { timeout: 200000 });
      const payload = (res?.data ?? res) as DashboardPayload;
      setData(payload);
      if (payload?.error) setError(payload.error);
    } catch (err: any) {
      // A 500 body can carry `detail` as an OBJECT ({"exception_type": …}); rendering that is a
      // React crash (error #31) that unmounts the page — the reader sees a blank screen instead of
      // the error. Coerce here, once, so no shape of `detail` can blank the board.
      const detail = err?.response?.data?.detail;
      const message = typeof detail === 'string'
        ? detail
        : detail ? JSON.stringify(detail)
        : (err?.message || '看板取数失败');
      setError(message);
    } finally {
      setLoading(false);
    }
  }, [key, filter]);

  useEffect(() => { void ontology.ensureReady().then(() => load(false)); }, [load]);

  // the WRITE side of this ontology: a declared verb, or nothing at all. A dashboard that shows a
  // 0-row decision log must be able to say whether a write path exists — and name it.
  useEffect(() => {
    if (!key) return;
    void (async () => {
      try {
        const res: any = await apiClient.get(`/api/ontology/${encodeURIComponent(key)}/actions`,
                                            { timeout: 60000 });
        const payload = res?.data ?? res;
        setVerbs(payload?.actions || []);
      } catch { setVerbs([]); }
    })();
  }, [key]);

  const unitOf = useCallback((metric?: string | null) => {
    const entry = metric ? (data?.metrics?.[metric] || null) : null;
    return { label: entry?.label ?? null, unit: entry?.unit ?? null };
  }, [data]);

  const events = data?.events || [];
  const panels = data?.panels || [];
  // A panel may declare `section` in dashboard.json. The board then reads as chapters instead of one
  // flat grid — a 12-panel ESG board is unreadable without it, and the ordering is the DECLARATION's,
  // never the page's. A panel without `section` keeps the old behaviour: one unnamed group.
  const sectioned = (() => {
    const out: Array<{ heading?: string; hint?: string; panel?: (typeof panels)[number] }> = [];
    let current: string | undefined;
    for (const p of panels) {
      const sec = (p as { section?: string }).section;
      if (sec !== current) {
        current = sec;
        if (sec) out.push({ heading: sec, hint: (p as { section_hint?: string }).section_hint });
      }
      out.push({ panel: p });
    }
    return out;
  })();
  const focusKey = focus?.key || null;
  const copy = async (text: string, id: string) => {
    try { await navigator.clipboard.writeText(text); setCopied(id); setTimeout(() => setCopied(null), 1600); } catch { /* clipboard denied */ }
  };

  if (!key) {
    return (
      <PageShell>
        <Hero icon={BarChart3} title="Ontology 看板"
              subtitle="这一页属于某一套数据：看板就是它的图表与数字，没有选中数据域就没有看板可取。" />
        <Card>
          <div style={{ fontSize: 12.5, color: t.textMuted, lineHeight: 1.7 }}>
            请先在数据域列表里选一个，再回到这里看它的看板。
          </div>
          <div style={{ marginTop: 10 }}>
            <Btn onClick={() => navigate('/ontology')}>
              <Boxes size={13} style={{ marginRight: 4 }} />打开数据域列表
            </Btn>
          </div>
        </Card>
      </PageShell>
    );
  }

  return (
    <PageShell>
      <div style={{ display: 'flex', gap: 20, alignItems: 'flex-start' }}>
      <div style={{ flex: 1, minWidth: 0 }}>
      <Hero
        icon={BarChart3}
        title={data?.title || 'Ontology 看板'}
        subtitle={data?.subtitle || "业务看板 —— 每个数都能点开看它怎么来的"}
        actions={
          <>
            {/* Opens THIS board's question dock (`DashboardChat` → the ontology's own ask pipeline),
                not the app's agent chat: the question here is "what does this ontology declare",
                answered by a compiled number, a refusal by name, and the SQL behind it. */}
            <Btn onClick={() => setChatOpen(o => !o)}
                 title={chatOpen ? '收起业务问答' : '打开业务问答：问这张板上的数，答得出来就给数并说明来源，答不出来明确说缺什么'}>
              <MessageSquare size={13} style={{ marginRight: 4 }} />
              {chatOpen ? '收起问答' : '问答'}
            </Btn>
            {(data?.see_also || []).map(link => (
              <Btn key={link.key} title={link.why || `打开另一个看板`}
                   onClick={async () => {
                     const target = (s.profiles || []).find(p => p.key === link.key);
                     if (!target) return;
                     // Switching boards resets everything that belonged to the previous one: the
                     // filter's dimension and value may not even exist over there, and the question
                     // dock is the other ontology's pipeline. The reload itself is driven by the
                     // `load` effect (its identity changes when the key does) — calling load() here
                     // too would fire a second fetch with the OLD key and could land last.
                     setFilter(null);
                     setFocus(null);
                     setChatOpen(false);
                     await ontology.select(target.url, target.key);
                   }}>
                <ArrowRightLeft size={13} style={{ marginRight: 4 }} />
                {link.label}
              </Btn>
            ))}
            <Btn onClick={() => load(true)} disabled={loading}>
              <RefreshCw size={13} style={{ animation: loading ? 'lc-spin 1s linear infinite' : undefined, marginRight: 4 }} />
              重算
            </Btn>
          </>
        }
      >
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', fontSize: 11, color: t.textMuted }}>
          <Chip colour={INFO}>数据域 {key || '—'}</Chip>
          {data && <Chip>{panels.length} 张图</Chip>}
          {data && <Chip colour={DANGER}>{data.holes?.length || 0} 处缺数据</Chip>}
          {data?.elapsed_ms != null && <span>取数 {data.elapsed_ms} 毫秒{data.cached ? ' · 缓存' : ''}</span>}
          {data?.declaration_stale && <Chip colour={DANGER}>口径已更新，需刷新</Chip>}
          {events.map(e => (
            <span key={e.id} title={e.note} style={{ color: DANGER }}>◆ {e.at} {e.label}</span>
          ))}
        </div>
      </Hero>

      {/* The cockpit: this board is rendered generically from the same declaration, but the SAME
          declaration also promises a fixed-layout set of pages (`dashboard.json` → `pages`). They are
          listed here, not auto-discovered: a page list the UI invented could point at files nobody
          promised. Opened in a new tab so the panel and the cockpit can sit side by side. */}
      {(data?.pages?.length || 0) > 0 && (
        <Card style={{ marginBottom: 16, padding: 0, overflow: 'hidden' }}>
          {/* The cockpit is EMBEDDED, not linked out: a new tab drops the app's chrome and reads as
              "another site". The tabs switch the iframe's src, so the pages feel like part of this
              board. Everything inside is the rendered HTML — the same numbers this page compiles. */}
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap',
                        padding: '10px 12px', borderBottom: `1px solid ${t.border}` }}>
            <span style={{ fontSize: 11, color: t.textDim, textTransform: 'uppercase', letterSpacing: 0.5 }}>
              驾驶舱
            </span>
            {(data?.pages || []).map((p, i) => {
              const activePage = cockpitPage ?? data?.pages?.[0]?.file;
              const on = activePage === p.file;
              return (
                <button key={p.file} onClick={() => setCockpitPage(p.file)}
                        title={p.note ? `${p.file} — ${p.note}` : p.file}
                        style={{
                          display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'pointer',
                          padding: '5px 10px', borderRadius: 8,
                          border: `1px solid ${on ? CYAN : t.border}`,
                          background: on ? `${CYAN}14` : 'transparent',
                          color: on ? CYAN : t.textPrimary, fontSize: 12, fontWeight: 600,
                        }}>
                  {i === 0 ? <BarChart3 size={13} /> : <Route size={13} />}
                  {p.label}
                </button>
              );
            })}
            <span style={{ flex: 1 }} />
            <a href={`/api/files/${encodeURIComponent(cockpitPage ?? data?.pages?.[0]?.file ?? '')}`}
               target="_blank" rel="noreferrer"
               style={{ fontSize: 11, color: t.textDim, textDecoration: 'none' }}>
              在新标签页打开 ↗
            </a>
          </div>
          <iframe
            key={cockpitPage ?? data?.pages?.[0]?.file}
            src={`/api/files/${encodeURIComponent(cockpitPage ?? data?.pages?.[0]?.file ?? '')}`}
            title={cockpitPage ?? '驾驶舱'}
            style={{ width: '100%', height: '82vh', border: 'none', display: 'block', background: '#0b1220' }}
          />
        </Card>
      )}

      {/* the filter bar: the values are the DECLARED groups of the emitting panels, so a choice can
          only ever be one the ontology can answer; the count next to each is that group's row count. */}
      {data?.value_sets && Object.keys(data.value_sets).length > 0 && (
        <Card style={{ marginBottom: 16, padding: 12 }}>
          <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', alignItems: 'center' }}>
            <span style={{ fontSize: 11, color: t.textDim, textTransform: 'uppercase', letterSpacing: 0.5 }}>
              交叉筛选
            </span>
            {Object.entries(data.value_sets).slice(0, 4).map(([dim, values]) => (
              <div key={dim} style={{ display: 'flex', gap: 5, alignItems: 'center', flexWrap: 'wrap' }}>
                <span style={{ fontSize: 11, color: t.textMuted, ...mono }}>{dim}</span>
                {values.slice(0, 8).map(v => {
                  const label = v === null ? '未判定' : String(v);
                  const active = filter?.dimension === dim && filter.value === label;
                  return (
                    <button
                      key={`${dim}-${label}`}
                      onClick={() => {
                        setFilter(active ? null : { dimension: dim, value: label });
                        void load(true);
                      }}
                      style={{
                        fontSize: 10.5, padding: '2px 8px', borderRadius: 999, cursor: 'pointer',
                        fontFamily: 'inherit', ...mono,
                        border: `1px solid ${active ? INFO : t.border}`,
                        background: active ? `${INFO}1f` : 'transparent',
                        color: active ? INFO : t.textMuted,
                      }}
                    >
                      {label}
                    </button>
                  );
                })}
                {values.length > 8 && (
                  <span style={{ fontSize: 10, color: t.textDim }}>+{values.length - 8}</span>
                )}
              </div>
            ))}
            {filter && (
              <Btn onClick={() => { setFilter(null); void load(true); }}>
                清除筛选
              </Btn>
            )}
          </div>
          {filter && (
            <div style={{ fontSize: 10.5, color: WARN, marginTop: 6, lineHeight: 1.5 }}>
              以下所有数字都按 <span style={mono}>{filter.dimension}={filter.value}</span> 重新取过；
              不能按此维度切的视图会显示拒答，而不是留在未筛选的样子。
            </div>
          )}
        </Card>
      )}

      {error && (
        <Card style={{ marginBottom: 18, borderColor: `${DANGER}66` }}>
          <div style={{ fontSize: 12.5, color: DANGER, lineHeight: 1.6 }}>
            <AlertTriangle size={14} style={{ verticalAlign: -2, marginRight: 5 }} />
            {error}
          </div>
          <div style={{ fontSize: 11, color: t.textMuted, marginTop: 6, lineHeight: 1.7 }}>
            这一页只画本看板自己的图表，也不会拿别的看板的数据来充数
            来填满它。上面这条是执行/取数时的真实原因：<b>数据库连不上</b>说明这台机器上没有那个库（或口令变量没配）；
            <b>还没有看板定义</b> 说明这套数据还没做出看板——两者是两件不同的事，别当成同一件来修。
          </div>
          <div style={{ marginTop: 10 }}>
            <Btn onClick={() => navigate('/ontology/browse')}>
              <Boxes size={13} style={{ marginRight: 4 }} />回到数据域列表
            </Btn>
          </div>
        </Card>
      )}

      {loading && !data && <Card><div style={{ fontSize: 12, color: t.textMuted }}>正在取数…</div></Card>}

      {data && (
        <>
          {data.briefing && <BriefingBlock briefing={data.briefing} />}

          <Section title="关键数字" hint="每个数都能点开看它怎么来的：用的哪批记录、按什么条件筛、算了多久">
            <KpiStrip kpis={data.kpis || []} />
          </Section>

          <Section title="图表" hint="点一个值可全页高亮对照；页面本身不做任何重算">
            <div ref={grid.ref}
                 style={{ display: 'grid', gridTemplateColumns: `repeat(${grid.cols}, minmax(0, 1fr))`, gap: 14 }}>
              {sectioned.map((entry, i) => entry.panel === undefined ? (
                <div key={`sec-${entry.heading}-${i}`} style={{ gridColumn: '1 / -1', marginTop: i === 0 ? 0 : 10 }}>
                  <div style={{ fontSize: 12.5, fontWeight: 600, color: t.textPrimary, letterSpacing: 0.2 }}>
                    {entry.heading}
                  </div>
                  {entry.hint && (
                    <div style={{ fontSize: 11, color: t.textMuted, marginTop: 2, lineHeight: 1.6 }}>{entry.hint}</div>
                  )}
                </div>
              ) : (() => { const p = entry.panel; return (
                <div key={p.id} style={{ gridColumn: ['slope', 'sankey', 'treemap', 'bubble', 'bar', 'table'].includes(p.kind) && grid.cols > 1 ? 'span 2' : undefined }}>
                  <PanelFrame panel={p} riskLegend={data.risks || {}} tone={p.kind === 'hole' ? DANGER : undefined}>
                    {p.kind === 'slope' && <SlopePanel panel={p} />}
                    {p.kind === 'series' && <SeriesPanel panel={p} events={events} />}
                    {(p.kind === 'bar' || p.kind === 'stacked') && <BarPanel panel={p} results={p.results} />}
                    {p.kind === 'donut' && <DonutPanel panel={p} results={p.results} />}
                    {p.kind === 'map' && <RegionMapPanel panel={p} results={p.results}
                                                        tiles={(p as unknown as { tiles?: Record<string, [number, number]> }).tiles} />}
                    {/* A grouped metric declared `render: table` is a ranked list, not a chart: 208 owners
                        would be 208 unreadable bars, and the panel already says `limit`. */}
                    {p.kind === 'table' && (
                      <RankedPanel
                        panel={p}
                        focus={null}
                        onFocus={() => undefined}
                        showAll={!!expanded[p.id]}
                        onToggleAll={() => setExpanded(e => ({ ...e, [p.id]: !e[p.id] }))}
                      />
                    )}
                    {p.kind === 'ranked' && (
                      <RankedPanel
                        panel={p}
                        focus={p.emit_filter?.dimension === 'plate' ? (filter?.dimension === 'plate' ? filter.value : null) : null}
                        onFocus={k => {
                          setFocus(k ? { panel: p.id, key: k } : null);
                          if (p.emit_filter?.dimension === 'plate' && k) {
                            setFilter({ dimension: 'plate', value: k });
                            void load(true);
                          }
                        }}
                        showAll={!!expanded[p.id]}
                        onToggleAll={() => setExpanded(e => ({ ...e, [p.id]: !e[p.id] }))}
                      />
                    )}
                    {p.kind === 'matrix' && <MatrixPanel panel={p} />}
                    {p.kind === 'composition' && <CompositionPanel panel={p} />}
                    {p.kind === 'hole' && <DispatchPanel panel={p} verbs={verbs} />}
                    {p.kind === 'sankey' && <SankeyPanel panel={p} results={p.results} />}
                    {p.kind === 'flow' && <FlowPanel panel={p} results={p.results} />}
                    {p.kind === 'bubble' && <BubblePanel panel={p} results={p.results} />}
                    {p.kind === 'treemap' && <TreemapPanel panel={p} results={p.results} />}
                    {p.kind === 'parallel' && <ParallelPanel panel={p} results={p.results} />}
                  </PanelFrame>
                </div>
              ); })())}
            </div>
          </Section>

          {focusKey && (
            <Card style={{ marginBottom: 18, padding: 12 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', fontSize: 12 }}>
                <Chip colour={INFO}>已选 {focusKey}</Chip>
                <span style={{ color: t.textMuted }}>
                  它的数就在上面那张表的行里。跨面板按值过滤还没有声明——所以这里只做高亮，不改数。
                </span>
                <Btn onClick={() => copy(`按车辆看${panels.find(p => p.id === focus?.panel)?.title || ''}`, 'q')}>
                  <Copy size={12} style={{ marginRight: 4 }} />{copied === 'q' ? '已复制' : '复制问题'}
                </Btn>
                <Btn onClick={() => setFocus(null)}>清除</Btn>
              </div>
            </Card>
          )}

          <Section
            title="空洞"
            hint="这些指标拒绝回答，并说出缺的是哪条声明——空洞是结论，不是加载失败"
          >
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(320px, 1fr))', gap: 12 }}>
              {(data.holes || []).map(h => (
                <Card key={h.metric} style={{ padding: 14, borderColor: `${DANGER}44` }}>
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 6 }}>
                    <AlertTriangle size={13} color={DANGER} />
                    <span style={{ fontSize: 12.5, fontWeight: 700, color: t.textPrimary }}>{h.label || h.metric}</span>
                    <Chip colour={h.status === 'refused' ? DANGER : WARN}>{h.status === 'refused' ? '拒答' : '已答（声明过期）'}</Chip>
                  </div>
                  <div style={{ fontSize: 11, color: t.textMuted, lineHeight: 1.55, ...mono }}>{h.reason}</div>
                  {h.why && <div style={{ fontSize: 11, color: t.textMuted, lineHeight: 1.55, marginTop: 6 }}>{h.why}</div>}
                </Card>
              ))}
              {(data.refused || []).map(r => (
                <Card key={r.metric} style={{ padding: 14, borderColor: `${DANGER}66` }}>
                  <div style={{ fontSize: 12.5, fontWeight: 700, color: DANGER, marginBottom: 6 }}>
                    未声明：{r.label || r.metric}
                  </div>
                  <div style={{ fontSize: 11, color: t.textMuted, ...mono }}>{r.refused}</div>
                </Card>
              ))}
            </div>
          </Section>

          <Section title="数据说明" hint="这张看板上每个数都遵守下面三条，其余的都还在缺口清单里">
            <Card style={{ padding: 14 }}>
              <ul style={{ margin: 0, paddingLeft: 18, fontSize: 11.5, color: t.textMuted, lineHeight: 1.8 }}>
                <li><Sigma size={12} style={{ verticalAlign: -2 }} /> 比率只在同一批明细上算（分子分母同一口径）；口径对不上一律不出数，并说明缺什么。</li>
                <li><Route size={12} style={{ verticalAlign: -2 }} /> 时间轴只按业务确认过的日期列切分；没有确认过日期口径的指标不出趋势。</li>
                <li><Sparkles size={12} style={{ verticalAlign: -2 }} /> 每个数都能点开看到来源与计算过程；分项之和必须回到合计，另有一条独立算法对账，对不上就不上墙。</li>
              </ul>
            </Card>
          </Section>
        </>
      )}
      </div>

      {/* The business question lives here, next to the business numbers. Sticky so scrolling the
          panels never takes the input away; opened by the 问答 button in the header. */}
      {chatOpen && (
        <div style={{ width: 360, flex: 'none', position: 'sticky', top: 0 }}>
          <DashboardChat ontologyKey={key} unitOf={unitOf} onClose={() => setChatOpen(false)} />
        </div>
      )}
      </div>
    </PageShell>
  );
}
