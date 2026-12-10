/**
 * dashboardCharts — the panel kinds that need a layout algorithm, kept out of the page.
 *
 * The rule the whole dashboard is built on holds here too: **a chart never computes a value**. Every
 * number arrives already compiled by the ontology (`/api/ontology/{key}/dashboard/panels`); these
 * components only decide where to put it. That is why each of them takes `results` and a declaration,
 * never a formula.
 *
 *  · Sankey  — every band is ONE declared group value (`metric:key`). Nothing is summed to make a
 *              band; flow conservation is checked server-side by gate D8, so a chart that draws is a
 *              chart whose flows balance.
 *  · Bubble  — four declared channels (x / y / size / colour). An object missing a channel is drawn
 *              hollow and COUNTED in the footer, never silently dropped.
 *  · Treemap — 2-key grouped sum. A NULL group (unjudged liability) is a real cell: it is drawn grey
 *              and labelled "无金额", because drawing it as 0 would be the lie.
 *  · Parallel — 2+ scalar metrics side by side. No difference bar: subtracting two grains is not a
 *              declared operation yet.
 */
import { useCallback, useMemo, useState } from 'react';
import { sankey, sankeyLinkHorizontal, sankeyJustify } from 'd3-sankey';
import ReactFlow, {
  Background, BackgroundVariant, Controls, Handle, MarkerType, Position,
  ReactFlowProvider, type Edge, type Node, type NodeProps,
} from 'reactflow';
import 'reactflow/dist/style.css';
import { hierarchy, treemap as d3treemap } from 'd3-hierarchy';
import { useLayoutTokens } from '../../components/layout2/tokens';
import { mono, DANGER, INFO, SUCCESS, VIOLET, WARN, CYAN } from './ui';

export interface ChartMetric {
  status: string;
  keys?: number;
  unit?: string | null;
  label?: string | null;
  rows?: Array<Array<string | number | boolean | null>>;
  refused?: string;
}

const fmtNum = (v: number | null | undefined, unit?: string | null): string => {
  if (v === null || v === undefined) return '—';
  const n = Number(v);
  if (unit === 'ratio') return `${(n * 100).toFixed(1)}%`;
  if (unit === 'money') return `¥${n.toLocaleString('zh-CN', { maximumFractionDigits: 0 })}`;
  if (Math.abs(n - Math.round(n)) < 1e-9) return n.toLocaleString('zh-CN', { maximumFractionDigits: 0 });
  return n.toFixed(1);
};

/** The rows of a compiled metric, or [] — one place so a refused metric reads as "no rows". */
function rowsOf(res: ChartMetric | undefined): Array<Array<string | number | boolean | null>> {
  if (!res || res.status !== 'ok') return [];
  return (res.rows || []) as Array<Array<string | number | boolean | null>>;
}

/** One declared group value: `metric` + `key` (1 or 2 keys, "k1|k2", case-insensitive). */
function lookup(res: ChartMetric | undefined, key: string | null | undefined): number | null {
  if (!res || res.status !== 'ok' || !key) return null;
  const want = key.toLowerCase().split('|').map(s => s.trim());
  for (const row of res.rows || []) {
    const keys = row.slice(0, -1).map(k => (k === null ? 'null' : String(k).toLowerCase()));
    if (keys.length === want.length && keys.every((k, i) => k === want[i])) {
      return row[row.length - 1] as number;
    }
  }
  return null;
}

// ── Sankey ────────────────────────────────────────────────────────────────────────────────────
interface NodeDetail { message?: string; metrics?: string[]; source?: string }
interface PanelNode { id: string; label?: string; detail?: NodeDetail }

export function SankeyPanel({
  panel, results,
}: {
  panel: {
    nodes?: Array<{ id: string; label: string }>;
    links?: Array<{ from: string; to: string; metric: string; key: string }>;
    results?: Record<string, ChartMetric>;
  };
  results: Record<string, ChartMetric>;
}) {
  const t = useLayoutTokens();
  const [selected, setSelected] = useState<string | null>(null);
  const W = 520, H = 260;
  const { nodes, links, missing } = useMemo(() => {
    const bad: string[] = [];
    const linksOut = (panel.links || []).map(l => {
      // A link with NO `key` is a SCALAR band: a funnel's 8 → 7 → 5 → 3, where each band is one
      // whole-table count rather than one cell of a group. `lookup(res, undefined)` returns null,
      // which silently dropped every band and drew an empty frame — the numbers were compiled and
      // the chart was blank.
      const res = panel.results?.[l.metric] || results[l.metric];
      const value = l.key ? lookup(res, l.key) : (res?.status === 'ok' ? (res.rows?.[0]?.[0] as number ?? null) : null);
      if (value === null) bad.push(`${l.from}→${l.to} (${l.metric}${l.key ? ':' + l.key : ''})`);
      return { source: l.from, target: l.to, value: value ?? 0 };
    }).filter(l => l.value > 0);
    return { nodes: panel.nodes || [], links: linksOut, missing: bad };
  }, [panel, results]);

  const layout = useMemo(() => {
    const gen = sankey()
      .nodeId((d: any) => d.id)
      .nodeWidth(12)
      .nodePadding(14)
      .nodeAlign(sankeyJustify)
      .extent([[8, 8], [W - 8, H - 8]]);
    try {
      return gen({ nodes: nodes.map(n => ({ ...n })), links: links.map(l => ({ ...l })) });
    } catch {
      return null;
    }
  }, [nodes, links]);

  if (!layout) {
    return <div style={{ fontSize: 11, color: WARN }}>流向画不出来（节点/链接不一致）。</div>;
  }
  const colorOf = (id: string) =>
    id.includes('late') || id === 'suburb' ? DANGER : id === 'ontime' || id === 'core' ? SUCCESS : CYAN;
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} role="img">
        {layout.links.map((l: any, i: number) => (
          <path
            key={i}
            d={sankeyLinkHorizontal()(l) || ''}
            fill="none"
            stroke={colorOf(String(l.target.id))}
            strokeOpacity={0.28}
            strokeWidth={Math.max(1, l.width)}
          >
            <title>{`${l.source.label || l.source.id} → ${l.target.label || l.target.id}: ${l.value.toLocaleString()}`}</title>
          </path>
        ))}
        {layout.nodes.map((n: any, i: number) => {
          // A node may declare `detail`: click it and the message + its metrics open under the
          // chart. The message is rendered SERVER-SIDE from placeholders (run_dashboard fills it),
          // so a node's explanation cannot drift from the number it explains.
          const nodeSpec = (panel.nodes || []).find(x => x.id === n.id) as
            (PanelNode & { detail?: NodeDetail }) | undefined;
          const hasDetail = !!nodeSpec?.detail;
          const picked = selected === n.id;
          return (
            <g key={i}
               onClick={() => setSelected(picked ? null : String(n.id))}
               style={{ cursor: 'pointer' }}>
              <rect x={n.x0} y={n.y0} width={Math.max(2, n.x1 - n.x0)} height={Math.max(2, n.y1 - n.y0)}
                fill={colorOf(String(n.id))} rx={2}
                stroke={picked ? t.textPrimary : 'none'} strokeWidth={picked ? 1.5 : 0} />
              <text x={n.x0 < W / 2 ? n.x1 + 5 : n.x0 - 5} y={(n.y0 + n.y1) / 2}
                fontSize={10} textAnchor={n.x0 < W / 2 ? 'start' : 'end'}
                fill={t.textPrimary}
                style={{ textDecoration: hasDetail ? 'underline dotted' : 'none' }}>
                {n.label || n.id} {Number(n.value || 0).toLocaleString()}
              </text>
            </g>
          );
        })}
      </svg>
      {missing.length > 0 && (
        <div style={{ fontSize: 10.5, color: DANGER, ...mono }}>
          这些股没有编译值，未绘制：{missing.join(' · ')}
        </div>
      )}
      {selected && (() => {
        const spec = (panel.nodes || []).find(x => x.id === selected) as
          (PanelNode & { detail?: NodeDetail }) | undefined;
        const d = spec?.detail;
        // A click must answer, declared text or not (same rule as FlowCanvas above): a node with no
        // `detail` still has a name and a compiled value, and returning null made the click silent.
        const fallback = !d
          ? { message: '这一步没有补充文字说明；它的数就是图上这个格的数值。', source: undefined }
          : null;
        return (
          <div style={{ marginTop: 8, padding: 10, borderRadius: 6,
                        border: `1px solid ${t.border}`, background: `${CYAN}08` }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
              <div style={{ fontSize: 11.5, fontWeight: 600, color: t.textPrimary }}>
                {spec?.label || selected}
              </div>
              <button onClick={() => setSelected(null)}
                      style={{ border: 'none', background: 'transparent', cursor: 'pointer',
                               fontSize: 11, color: t.textMuted }}>收起</button>
            </div>
            {(d || fallback)?.message && (
              <div style={{ fontSize: 11, color: t.textPrimary, lineHeight: 1.65, marginTop: 4 }}>
                {(d || fallback)?.message}
              </div>
            )}
            {(d?.metrics || []).length > 0 && (
              <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', marginTop: 6 }}>
                {(d?.metrics || []).map(m => (
                  <span key={m} style={{ fontSize: 10.5, ...mono, color: t.textMuted }}>
                    {m} <b style={{ color: t.textPrimary }}>
                      {String(((panel.results?.[m]?.rows?.[0]?.[0]) ?? '—'))}
                    </b>
                  </span>
                ))}
              </div>
            )}
            {d?.source && (
              <div style={{ fontSize: 10, color: t.textDim, marginTop: 5 }}>来源：{d.source}</div>
            )}
          </div>
        );
      })()}
    </div>
  );
}



// ── Flow ──────────────────────────────────────────────────────────────────────────────────────
//
// A REAL FLOWCHART, drawn on the SAME canvas the app's own activities use (reactflow — the library
// behind WorkflowCanvas / ErDiagram / Neo4jNetwork): rounded boxes, arrow heads, dotted background,
// pan and zoom. It replaces a Sankey that encoded volume as BAND WIDTH, which was the wrong reading
// for these diagrams: a gate funnel is about "which gate ate the rest", and a 1-of-7 band is a
// hairline the reader cannot distinguish from a missing label.
//
// The canvas is a RENDERER, not a calculator. Position comes from the declaration (a node with no
// incoming link starts at column 0; every other node sits one column right of its furthest
// predecessor), and every number is a compiled metric value from `results`. Nothing is summed to
// invent a box, and an arrow with no compiled value is refused in the footer rather than drawn at 0.
//
// `tone` is DECLARED per node, never inferred: the funnel's successful endpoint is also a leaf, so
// "leaf means failure" would colour the good outcome red.
interface FlowNodeData {
  label: string;
  value: number | null;
  tone: string;
  hasDetail: boolean;
  /** Every node is clickable. `hasDetail` only says whether the declaration ALSO carries text —
   *  a box with no declared text still has numbers and arrows, and clicking it used to do nothing
   *  at all (cursor stayed default, no handler). Measured 2026-12-10 on esg_labor_v1's
   *  `policy_flow`: 8 boxes, 0 details, "I click the box but nothing happens". */
  inValue: number | null;
  outValue: number | null;
  feeds: string[];
  drains: string[];
  onPick: (id: string) => void;
}

function FlowBox({ id, data, selected }: NodeProps<FlowNodeData>) {
  const t = useLayoutTokens();
  const TONE: Record<string, string> = { ok: SUCCESS, bad: DANGER, warn: WARN, neutral: CYAN };
  const colour = TONE[data.tone] || CYAN;
  return (
    <div
      onClick={() => data.onPick(id)}
      title="点开看这一步的数从哪来、往哪去"
      style={{
        width: 156, minHeight: 52, borderRadius: 8, padding: '7px 10px',
        border: `1.2px solid ${selected ? t.textPrimary : colour}`,
        background: `${colour}${selected ? '2A' : '14'}`,
        boxShadow: selected ? `0 0 0 2px ${colour}55` : undefined,
        cursor: 'pointer',
        display: 'flex', flexDirection: 'column', justifyContent: 'space-between', gap: 4,
      }}
    >
      <div style={{
        fontSize: 10.5, lineHeight: 1.35, color: t.textPrimary,
        textDecoration: data.hasDetail ? 'underline dotted' : 'none',
      }}>
        {data.label}
      </div>
      <div style={{ fontSize: 11.5, fontWeight: 600, color: colour, ...mono, textAlign: 'right' }}>
        {data.value === null ? '—' : fmtNum(data.value)}
      </div>
      <Handle type="target" position={Position.Left} style={{ opacity: 0 }} />
      <Handle type="source" position={Position.Right} style={{ opacity: 0 }} />
    </div>
  );
}

const flowNodeTypes = { flowBox: FlowBox };

function FlowCanvas({
  panel, results,
}: {
  panel: {
    nodes?: Array<{ id: string; label?: string; tone?: string; detail?: NodeDetail }>;
    links?: Array<{ from: string; to: string; metric: string; key?: string | null }>;
    legend?: string;
    results?: Record<string, ChartMetric>;
  };
  results: Record<string, ChartMetric>;
}) {
  const t = useLayoutTokens();
  const [selected, setSelected] = useState<string | null>(null);
  const onPick = useCallback((id: string) => setSelected(prev => (prev === id ? null : id)), []);

  const { nodes, edges, missing } = useMemo(() => {
    const specs = panel.nodes || [];
    const valueOf = (l: { metric: string; key?: string | null }): number | null => {
      const res = panel.results?.[l.metric] || results[l.metric];
      if (!res || res.status !== 'ok') return null;
      if (l.key) return lookup(res, l.key);
      const v = res.rows?.[0]?.[0];
      if (v === null || v === undefined) return null;
      const n = Number(v);
      return Number.isNaN(n) ? null : n;
    };
    const bad: string[] = [];
    const links: Array<{ from: string; to: string; value: number }> = [];
    for (const l of panel.links || []) {
      const v = valueOf(l);
      if (v === null) { bad.push(`${l.from}→${l.to} (${l.metric}${l.key ? ':' + l.key : ''})`); continue; }
      links.push({ from: l.from, to: l.to, value: v });
    }

    // column = longest path from a root, so every arrow points rightward
    const level = new Map<string, number>(specs.map(s => [s.id, 0]));
    for (let pass = 0; pass < specs.length; pass += 1) {
      let moved = false;
      for (const e of links) {
        if (!level.has(e.from) || !level.has(e.to)) continue;
        const want = (level.get(e.from) as number) + 1;
        if (want > (level.get(e.to) as number)) { level.set(e.to, want); moved = true; }
      }
      if (!moved) break;
    }
    const inSum = new Map<string, number>();
    const outSum = new Map<string, number>();
    for (const e of links) {
      inSum.set(e.to, (inSum.get(e.to) || 0) + e.value);
      outSum.set(e.from, (outSum.get(e.from) || 0) + e.value);
    }

    const COL_W = 232, ROW_H = 84;
    const byCol = new Map<number, typeof specs>();
    for (const s of specs) {
      const lv = level.get(s.id) ?? 0;
      byCol.set(lv, [...(byCol.get(lv) || []), s]);
    }
    const rows = Math.max(...[...byCol.values()].map(g => g.length), 1);
    // The link labels a reader needs when they click a box: 「上游：政策要求 8」. They come from the
    // declared links + the metric's own business label, never from the SQL.
    const labelOf = (m: string): string => (panel.results?.[m] || results[m])?.label || m;
    const incoming = new Map<string, string[]>();
    const outgoing = new Map<string, string[]>();
    for (const l of panel.links || []) {
      const res = panel.results?.[l.metric] || results[l.metric];
      const v = valueOf(l);
      if (v === null || !res) continue;
      const shown = l.key ? String(l.key) : fmtNum(v);
      const note = `${labelOf(l.metric)} · ${shown}`;
      outgoing.set(l.from, [...(outgoing.get(l.from) || []), note]);
      incoming.set(l.to, [...(incoming.get(l.to) || []), note]);
    }
    const rfNodes: Array<Node<FlowNodeData>> = specs.map(s => {
      const lv = level.get(s.id) ?? 0;
      const col = byCol.get(lv) || [];
      const row = col.findIndex(x => x.id === s.id);
      const top = (rows - col.length) * (ROW_H / 2);
      return {
        id: s.id,
        type: 'flowBox',
        position: { x: lv * COL_W, y: top + row * ROW_H },
        data: {
          label: s.label || s.id,
          value: Math.max(inSum.get(s.id) || 0, outSum.get(s.id) || 0) || null,
          tone: s.tone || 'neutral',
          hasDetail: !!s.detail,
          inValue: inSum.has(s.id) ? inSum.get(s.id) as number : null,
          outValue: outSum.has(s.id) ? outSum.get(s.id) as number : null,
          feeds: incoming.get(s.id) || [],
          drains: outgoing.get(s.id) || [],
          onPick,
        },
      };
    });
    const rfEdges: Edge[] = links.map((e, i) => ({
      id: `e${i}`,
      source: e.from,
      target: e.to,
      type: 'bezier',
      label: fmtNum(e.value),
      labelShowBg: true,
      labelBgPadding: [4, 2],
      labelBgStyle: { fill: 'var(--bg, transparent)' },
      labelStyle: { fontSize: 10, fill: t.textPrimary },
      style: { stroke: t.textMuted, strokeWidth: 1.3 },
      markerEnd: { type: MarkerType.ArrowClosed, color: t.textMuted, width: 14, height: 14 },
    }));
    return { nodes: rfNodes, edges: rfEdges, missing: bad };
  }, [panel, results, onPick, t.textMuted, t.textPrimary]);

  const spec = selected ? nodes.find(n => n.id === selected) : null;
  const declared = selected
    ? (panel.nodes || []).find(x => x.id === selected)
    : undefined;
  const detail = declared?.detail;

  return (
    <div>
      <div style={{ height: 340, border: `1px solid ${t.border}`, borderRadius: 6,
                    background: 'transparent' }}>
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={flowNodeTypes}
          fitView
          fitViewOptions={{ padding: 0.18 }}
          minZoom={0.3}
          maxZoom={1.6}
          nodesConnectable={false}
          proOptions={{ hideAttribution: true }}
          onNodeClick={(_e, n) => onPick(n.id)}
        >
          <Background variant={BackgroundVariant.Dots} gap={14} size={1} color={t.border} />
          <Controls showInteractive={false} />
        </ReactFlow>
      </div>
      {/* The one-line unit note. A funnel's numbers are counts of a COMPOSITE unit (「政策 × 站点」),
          and a reader who is not told that reads 「8」 as 「8 policies」. The note is declared by the
          board and its numbers are placeholders, so it cannot drift from the data. */}
      {panel.legend && (
        <div style={{ fontSize: 10.5, color: t.textMuted, marginTop: 5, lineHeight: 1.5 }}>
          {panel.legend}
        </div>
      )}
      {missing.length > 0 && (
        <div style={{ fontSize: 10.5, color: DANGER, ...mono }}>
          这些箭头没有编译值，未绘制：{missing.join(' · ')}
        </div>
      )}
      {/* A CLICK ALWAYS ANSWERS. Before this, the panel rendered only when the node carried a
          declared `detail` — and `policy_flow` on esg_labor_v1 declares 8 boxes and 0 details, so the
          whole diagram was dead: no cursor, no tooltip, no panel. Reading a flowchart is asking about
          one box at a time, so every box now opens: the declared text when there is one, and
          otherwise the numbers that ARE compiled (what flows in, what flows out, and which links
          those are). */}
      {selected && spec && (
        <div style={{ marginTop: 8, padding: 10, borderRadius: 6,
                      border: `1px solid ${t.border}`, background: `${CYAN}08` }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
            <div style={{ fontSize: 11.5, fontWeight: 600, color: t.textPrimary }}>
              {declared?.label || spec.data.label}
            </div>
            <button onClick={() => setSelected(null)}
                    style={{ border: 'none', background: 'transparent', cursor: 'pointer',
                             fontSize: 11, color: t.textMuted }}>收起</button>
          </div>
          {detail?.message && (
            <div style={{ fontSize: 11, color: t.textPrimary, lineHeight: 1.65, marginTop: 4 }}>
              {detail.message}
            </div>
          )}
          <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', marginTop: 6,
                        fontSize: 10.5, color: t.textMuted }}>
            <span>流入 <b style={{ color: t.textPrimary }}>
              {spec.data.inValue === null ? '—' : fmtNum(spec.data.inValue)}</b></span>
            <span>流出 <b style={{ color: t.textPrimary }}>
              {spec.data.outValue === null ? '—' : fmtNum(spec.data.outValue)}</b></span>
          </div>
          {spec.data.feeds.length > 0 && (
            <div style={{ fontSize: 10.5, color: t.textMuted, marginTop: 5, lineHeight: 1.6 }}>
              上游：{spec.data.feeds.join('；')}
            </div>
          )}
          {spec.data.drains.length > 0 && (
            <div style={{ fontSize: 10.5, color: t.textMuted, marginTop: 3, lineHeight: 1.6 }}>
              去向：{spec.data.drains.join('；')}
            </div>
          )}
          {(detail?.metrics || []).length > 0 && (
            <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', marginTop: 6 }}>
              {(detail?.metrics || []).map(m => (
                <span key={m} style={{ fontSize: 10.5, color: t.textMuted }}>
                  {(panel.results?.[m]?.label) || m} <b style={{ color: t.textPrimary }}>
                    {String(((panel.results?.[m]?.rows?.[0]?.[0]) ?? '—'))}
                  </b>
                </span>
              ))}
            </div>
          )}
          {detail?.source && (
            <div style={{ fontSize: 10, color: t.textDim, marginTop: 5 }}>来源：{detail.source}</div>
          )}
          {!detail && (
            <div style={{ fontSize: 10, color: t.textDim, marginTop: 5 }}>
              这一步没有补充文字说明；上面两个数就是它在这一版里的全部事实。
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** The activities' canvas needs a provider above it (`ErDiagram` does the same). */
export function FlowPanel(props: Parameters<typeof FlowCanvas>[0]) {
  return (
    <ReactFlowProvider>
      <FlowCanvas {...props} />
    </ReactFlowProvider>
  );
}

// ── Bubble ───────────────────────────────────────────────────────────────────────────────────
export function BubblePanel({
  panel, results,
}: {
  panel: {
    x?: string | { dimension?: string; order?: string[] };
    y?: string; size?: string; color?: string;
    color_labels?: Record<string, string>;
  };
  results: Record<string, ChartMetric>;
}) {
  const t = useLayoutTokens();
  const W = 520, H = 270, pad = { l: 46, r: 12, t: 12, b: 30 };
  const asName = (v: unknown) => (typeof v === 'string' ? v : undefined);
  const xs = asName(panel.x) ? results[asName(panel.x) as string] : undefined;
  const ys = asName(panel.y) ? results[asName(panel.y) as string] : undefined;
  const sz = asName(panel.size) ? results[asName(panel.size) as string] : undefined;
  const col = asName(panel.color) ? results[asName(panel.color) as string] : undefined;

  // A colour channel is a declared metric keyed by the bubble's own key; its VALUE says which side of
  // the legend an object is on. `true` is what a boolean axiom yields, but a flag declared as a
  // count (`sum(cast(core_zone_permit as int))`, the shape that compiles on postgres) yields 1 — so
  // reading only the literal "true" left every bubble the same default colour while the legend
  // claimed two groups. Measured on logistics' vehicle_bubble.
  const isTrue = (v: unknown) => ['true', '1', 'yes'].includes(String(v).toLowerCase());
  const colourOf = (key: string): string | null => {
    if (!col) return null;
    for (const row of col.rows || []) {
      if (String(row[0]) === key) return isTrue(row[1]) ? INFO : VIOLET;
    }
    return null;
  };

  const points = useMemo(() => {
    const xBy = new Map((xs?.rows || []).map(r => [String(r[0]), Number(r[1])]));
    const yBy = new Map((ys?.rows || []).map(r => [String(r[0]), Number(r[1])]));
    const sBy = new Map((sz?.rows || []).map(r => [String(r[0]), Number(r[1])]));
    const all = [...xBy.keys()];
    return all.map(k => ({
      key: k,
      x: xBy.get(k),
      y: yBy.get(k),
      size: sBy.get(k) ?? null,
      colour: colourOf(k),
    }));
  }, [xs, ys, sz, col]);

  const complete = points.filter(p => p.x !== undefined && p.y !== undefined && p.size !== null);
  const gaps = points.length - complete.length;
  if (!complete.length) {
    return <div style={{ fontSize: 11, color: WARN }}>没有同时具备 x/y/size 的对象，气泡画不出来。</div>;
  }
  const xMin = Math.min(...complete.map(p => p.x as number)), xMax = Math.max(...complete.map(p => p.x as number));
  const yMin = Math.min(...complete.map(p => p.y as number)), yMax = Math.max(...complete.map(p => p.y as number));
  const sizeMax = Math.max(...complete.map(p => p.size as number), 1);
  const px = (v: number) => pad.l + (W - pad.l - pad.r) * ((v - xMin) / (xMax - xMin || 1));
  const py = (v: number) => H - pad.b - (H - pad.t - pad.b) * ((v - yMin) / (yMax - yMin || 1));

  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} role="img">
        <line x1={pad.l} y1={H - pad.b} x2={W - pad.r} y2={H - pad.b} stroke={t.border} />
        <line x1={pad.l} y1={pad.t} x2={pad.l} y2={H - pad.b} stroke={t.border} />
        <text x={(W + pad.l) / 2} y={H - 8} fontSize={9} textAnchor="middle" fill={t.textDim}>
          {xs?.label || asName(panel.x) || 'x'} →
        </text>
        <text x={4} y={pad.t + 6} fontSize={9} fill={t.textDim}>{ys?.label || asName(panel.y) || 'y'}</text>
        {complete.map(p => {
          const r = 2 + 7 * Math.sqrt((p.size as number) / sizeMax);
          return (
            <circle
              key={p.key}
              cx={px(p.x as number)} cy={py(p.y as number)} r={r}
              fill={p.colour ? `${p.colour}aa` : `${CYAN}88`}
              stroke={p.colour || CYAN} strokeWidth={1}
            >
              <title>{`${p.key} · ${xs?.label || 'x'} ${fmtNum(p.x, xs?.unit)} · ${ys?.label || 'y'} ${fmtNum(p.y, ys?.unit)} · ${(p.size as number).toLocaleString()} 站`}</title>
            </circle>
          );
        })}
        <text x={pad.l} y={H - pad.b + 12} fontSize={8.5} fill={t.textDim}>{fmtNum(xMin, xs?.unit)}</text>
        <text x={W - pad.r} y={H - pad.b + 12} fontSize={8.5} textAnchor="end" fill={t.textDim}>{fmtNum(xMax, xs?.unit)}</text>
      </svg>
      <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', fontSize: 10, color: t.textMuted }}>
        {panel.color_labels && Object.entries(panel.color_labels).map(([k, label]) => (
          <span key={k} style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            <span style={{ width: 7, height: 7, borderRadius: 4, background: isTrue(k) ? INFO : VIOLET }} />
            {label}
          </span>
        ))}
        {gaps > 0 && (
          <span style={{ color: WARN }}>
            {gaps} 个对象缺通道未绘制（D9 要求这条数字可见）
          </span>
        )}
      </div>
    </div>
  );
}

// ── Treemap ─────────────────────────────────────────────────────────────────────────────────
export function TreemapPanel({
  panel, results,
}: {
  panel: { metric?: string; null_label?: string; row_label?: string; col_label?: string };
  results: Record<string, ChartMetric>;
}) {
  const t = useLayoutTokens();
  const res = panel.metric ? results[panel.metric] : undefined;
  const W = 520, H = 250;
  const cells = useMemo(() => (res?.rows || []).map(r => ({
    k1: r[0] === null ? (panel.null_label || '（未判定）') : String(r[0]),
    k2: r[1] === null ? '—' : String(r[1]),
    value: r[r.length - 1] === null ? null : Number(r[r.length - 1]),
  })), [res, panel.null_label]);

  const root = useMemo(() => {
    if (!cells.length) return null;
    const byTop = new Map<string, Array<{ k2: string; value: number | null }>>();
    cells.forEach(c => {
      const list = byTop.get(c.k1) || [];
      list.push({ k2: c.k2, value: c.value });
      byTop.set(c.k1, list);
    });
    return hierarchy({
      children: [...byTop.entries()].map(([k1, leaves]) => ({
        name: k1,
        children: leaves.map(l => ({ name: `${k1} · ${l.k2}`, value: l.value, nullValue: l.value === null })),
      })),
    })
      .sum((d: any) => (d.value === null || d.value === undefined ? 0 : d.value))
      .sort((a, b) => (b.value || 0) - (a.value || 0));
  }, [cells]);

  if (!root) return <div style={{ fontSize: 11, color: WARN }}>没有可画的格子。</div>;
  const laid = d3treemap().size([W, H]).paddingInner(3).paddingTop(14)(root as any);
  const colour = (name: string) =>
    name.includes(panel.null_label || '（未判定）') ? `${t.textDim}` :
    name.startsWith('driver') ? INFO : name.startsWith('labourer') ? VIOLET : CYAN;

  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} role="img">
        {(laid as any).descendants().filter((d: any) => d.depth === 1).map((d: any) => (
          <text key={`h-${d.data.name}`} x={d.x0 + 2} y={d.y0 - 3} fontSize={9.5} fill={t.textMuted}>
            {d.data.name}
          </text>
        ))}
        {(laid as any).leaves().map((d: any) => {
          const isNull = d.data.nullValue;
          const w = d.x1 - d.x0, h = d.y1 - d.y0;
          return (
            <g key={d.data.name}>
              <rect x={d.x0} y={d.y0} width={w} height={h} rx={3}
                fill={isNull ? `${t.border}` : `${colour(d.data.name)}cc`}
                stroke={isNull ? DANGER : 'none'} strokeDasharray={isNull ? '3 2' : undefined}
                strokeWidth={isNull ? 1 : 0}>
                <title>{`${d.data.name}: ${isNull ? '无金额（NULL）' : fmtNum(d.data.value, res?.unit)}`}</title>
              </rect>
              {w > 54 && h > 20 && (
                <text x={d.x0 + 4} y={d.y0 + 12} fontSize={9} fill={isNull ? DANGER : '#fff'}>
                  {isNull ? '无金额' : fmtNum(d.data.value, res?.unit)}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      <div style={{ fontSize: 10, color: t.textDim }}>
        {panel.row_label || '行'} × {panel.col_label || '列'}；虚线灰块 = {panel.null_label || 'NULL 分组'}（不是 0）。
      </div>
    </div>
  );
}

// ── Parallel (no difference drawn) ───────────────────────────────────────────────────────────
export function ParallelPanel({
  panel, results,
}: {
  panel: { metrics?: string[] };
  results: Record<string, ChartMetric>;
}) {
  const t = useLayoutTokens();
  const rows = (panel.metrics || []).map(name => {
    const res = results[name];
    const value = res?.rows?.[0]?.[0];
    return { name, label: res?.label || name, unit: res?.unit, value: value === undefined ? null : Number(value) };
  });
  const max = Math.max(...rows.map(r => Math.abs(r.value || 0)), 1);
  return (
    <div style={{ display: 'grid', gap: 10 }}>
      {rows.map(r => (
        <div key={r.name}>
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: t.textMuted }}>
            <span>{r.label}</span>
            <span style={{ ...mono, color: t.textPrimary }}>{fmtNum(r.value, r.unit)}</span>
          </div>
          <div style={{ height: 10, borderRadius: 5, background: `${t.border}55`, marginTop: 3 }}>
            <div style={{
              height: 10, borderRadius: 5, width: `${Math.max(1, (Math.abs(r.value || 0) / max) * 100)}%`,
              background: r.name.toLowerCase().includes('claim') ? DANGER : SUCCESS,
            }} />
          </div>
        </div>
      ))}
      <div style={{ fontSize: 10.5, color: WARN, lineHeight: 1.5 }}>
        两个数各自都来自已确认的口径；要画它们的差值，得先承认一套能跨口径相减的规则——目前还没有，所以这里不画，也不在页面里硬算。
      </div>
    </div>
  );
}
