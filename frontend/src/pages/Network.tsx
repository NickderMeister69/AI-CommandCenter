import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { AgentLoadStats, LoadStats, NetworkStats } from "../api/types";
import { totalOf } from "../claude";
import { Cost, UsageBar } from "../components/TokenMeter";
import { Badge, Empty, ErrorBox, PageHeader } from "../components/ui";
import { agentStatusLabel, formatCompact, formatInt, formatTime, taskStatusLabel } from "../labels";
import { useLiveQuery } from "../live";
import {
  buildNetwork,
  CORE_R,
  layoutMindmap,
  ORB_R,
  PILL_H,
  PILL_W,
  type AccountInfo,
  type MindMap,
  type MindNode,
  type NetLink,
  type NodeState,
} from "../network";

const stateInfo: Record<NodeState, { dot: string; label: string }> = {
  active: { dot: "var(--busy-dot)", label: "arbeitet" },
  waiting: { dot: "var(--stop-dot)", label: "wartet auf dich" },
  error: { dot: "var(--stop-dot)", label: "Fehler" },
  idle: { dot: "var(--ok-dot)", label: "bereit" },
  ended: { dot: "var(--n-600)", label: "beendet" },
  offline: { dot: "var(--n-600)", label: "offline" },
};

const kindLabel = {
  user: "Du",
  session: "Claude-Code-Sitzung (Haupt-Agent)",
  subagent: "Subagent (Worker)",
  "cc-agent": "Agent des Command Centers",
  task: "Aufgabe",
} as const;

const colorVar = (i: number) => (i < 0 ? "var(--core-2)" : `var(--b${i + 1})`);
const clip = (t: string, max: number) => (t.length > max ? `${t.slice(0, max - 1)}…` : t);
const isLive = (s: NodeState) => s === "active" || s === "waiting";
const isFaded = (s: NodeState) => s === "ended" || s === "offline";
const pctOf = (v: number) => `${Math.round(v * 100)} %`;
const rateOf = (v: number | null) => (v === null ? "–" : `${v.toLocaleString("de-DE")} Tokens/s`);

/** Messwerte zu einem Knoten: Command-Center-Agent per ID, Claude Code per „Sitzung:Agent“ (Sitzung = Haupt-Agent). */
function statOf(n: MindNode, stats: NetworkStats | undefined): (LoadStats & Partial<AgentLoadStats>) | undefined {
  if (!stats) return undefined;
  if (n.ccAgent) return stats.agents[n.ccAgent.id];
  if (n.session) return stats.observed[`${n.session.id}:${n.agent?.agent_id ?? "main"}`];
  return undefined;
}

// ------------------------------------------------------------------ Zeichenelemente

function Defs({ map }: { map: MindMap }) {
  const orbs = map.nodes.filter((n) => n.depth === 1);
  return (
    <defs>
      <filter id="mm-soft" x="-50%" y="-50%" width="200%" height="200%">
        <feGaussianBlur stdDeviation="3" />
      </filter>
      <filter id="mm-halo" x="-150%" y="-150%" width="400%" height="400%">
        <feGaussianBlur stdDeviation="16" />
      </filter>
      <marker id="mm-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
        <path d="M0,1 L9,5 L0,9 z" fill="var(--a-fill)" />
      </marker>
      <radialGradient id="mm-core" cx="38%" cy="32%" r="75%">
        <stop offset="0%" stopColor="#fff4dc" />
        <stop offset="38%" stopColor="var(--core-1)" />
        <stop offset="100%" stopColor="var(--core-2)" />
      </radialGradient>
      {[0, 1, 2, 3, 4, 5].map((i) => (
        <radialGradient key={i} id={`mm-orb-${i}`} cx="35%" cy="28%" r="85%">
          <stop offset="0%" stopColor={colorVar(i)} stopOpacity={0.95} />
          <stop offset="55%" stopColor={colorVar(i)} stopOpacity={0.35} />
          <stop offset="100%" stopColor="#070b14" stopOpacity={0.9} />
        </radialGradient>
      ))}
      {[0, 1, 2, 3, 4, 5].map((i) => (
        <linearGradient key={i} id={`mm-pill-${i}`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor={colorVar(i)} stopOpacity={0.22} />
          <stop offset="100%" stopColor={colorVar(i)} stopOpacity={0.06} />
        </linearGradient>
      ))}
      {/* Verlauf Kern → Kugel je Ast (absolute Koordinaten) */}
      {orbs.map((o) => (
        <linearGradient key={o.id} id={`mm-spoke-${o.id}`} gradientUnits="userSpaceOnUse" x1={0} y1={0} x2={o.x} y2={o.y}>
          <stop offset="0%" stopColor="var(--core-2)" />
          <stop offset="100%" stopColor={colorVar(o.color)} />
        </linearGradient>
      ))}
    </defs>
  );
}

function spokePath(o: MindNode): string {
  // vom Kernrand zur Kugel, als weiche S-Kurve
  const ang = Math.atan2(o.y, o.x);
  const sx = Math.cos(ang) * (CORE_R + 8);
  const sy = Math.sin(ang) * (CORE_R + 8);
  const ex = o.x - Math.cos(ang) * (ORB_R + 6);
  const ey = o.y - Math.sin(ang) * (ORB_R + 6);
  const mx = (sx + ex) / 2;
  return `M${sx},${sy} C${mx},${sy} ${mx},${ey} ${ex},${ey}`;
}

function branchPath(o: MindNode, p: MindNode): { d: string; ex: number } {
  const sx = o.x + o.side * (ORB_R + 4);
  const ex = p.x - o.side * (PILL_W / 2);
  const k = Math.abs(ex - sx) * 0.6;
  return { d: `M${sx},${o.y} C${sx + o.side * k},${o.y} ${ex - o.side * k},${p.y} ${ex},${p.y}`, ex };
}

function Spoke({ o }: { o: MindNode }) {
  const d = spokePath(o);
  return (
    <g opacity={isFaded(o.state) ? 0.35 : 1}>
      {isLive(o.state) && <path d={d} fill="none" stroke={colorVar(o.color)} strokeWidth={7} opacity={0.25} filter="url(#mm-soft)" />}
      <path d={d} fill="none" stroke={`url(#mm-spoke-${o.id})`} strokeWidth={2} strokeLinecap="round" opacity={isLive(o.state) ? 1 : 0.7} />
      {o.state === "active" && <path d={d} fill="none" stroke="#fff" strokeWidth={2} strokeLinecap="round" className="net-pulse" />}
    </g>
  );
}

function Branch({ o, p }: { o: MindNode; p: MindNode }) {
  const { d, ex } = branchPath(o, p);
  const c = colorVar(o.color);
  return (
    <g opacity={isFaded(p.state) ? 0.35 : 1}>
      {isLive(p.state) && <path d={d} fill="none" stroke={c} strokeWidth={5} opacity={0.25} filter="url(#mm-soft)" />}
      <path d={d} fill="none" stroke={c} strokeWidth={1.4} strokeOpacity={isLive(p.state) ? 0.95 : 0.55} />
      {p.state === "active" && <path d={d} fill="none" stroke="#fff" strokeWidth={1.6} strokeLinecap="round" className="net-pulse" />}
      <circle cx={ex} cy={p.y} r={2.8} fill={c} />
    </g>
  );
}

/** Delegation Sitzung → Agent: Bogen um den Kern herum, gestrichelt; fließt, solange der Agent daran arbeitet. */
function delegationPath(a: MindNode, b: MindNode): string {
  const ra = a.depth === 1 ? ORB_R + 6 : PILL_H / 2 + 4;
  const rb = ORB_R + 8;
  // Kontrollpunkt: Mitte, zur Mitte hin gezogen – aber nie durch den Kern
  let cx = (a.x + b.x) * 0.3;
  let cy = (a.y + b.y) * 0.3;
  const keep = CORE_R + 70;
  if (Math.hypot(cx, cy) < keep) {
    const sign = a.y + b.y >= 0 ? 1 : -1;
    cy = sign * keep;
    cx = Math.max(-keep, Math.min(keep, cx));
  }
  const ang = (px: number, py: number, qx: number, qy: number) => Math.atan2(qy - py, qx - px);
  const ta = ang(a.x, a.y, cx, cy);
  const tb = ang(b.x, b.y, cx, cy);
  const sx = a.x + Math.cos(ta) * ra;
  const sy = a.y + Math.sin(ta) * ra;
  const ex = b.x + Math.cos(tb) * rb;
  const ey = b.y + Math.sin(tb) * rb;
  return `M${sx},${sy} Q${cx},${cy} ${ex},${ey}`;
}

function Delegation({ link, a, b }: { link: NetLink; a: MindNode; b: MindNode }) {
  const d = delegationPath(a, b);
  const n = link.taskIds.length;
  return (
    <g aria-hidden="true">
      {link.active && <path d={d} fill="none" stroke="var(--a-fill)" strokeWidth={6} opacity={0.22} filter="url(#mm-soft)" />}
      <path
        d={d}
        fill="none"
        stroke="var(--a-fill)"
        strokeWidth={1.6}
        strokeOpacity={link.active ? 0.95 : 0.5}
        strokeDasharray="5 6"
        strokeLinecap="round"
        markerEnd="url(#mm-arrow)"
        className={link.active ? "mm-flow" : undefined}
      >
        <title>{`delegiert: ${n} ${n === 1 ? "Aufgabe" : "Aufgaben"}`}</title>
      </path>
    </g>
  );
}

function Core({ working }: { working: number }) {
  return (
    <g>
      <circle r={CORE_R + 40} fill="var(--core-glow)" opacity={0.55} filter="url(#mm-halo)" />
      <circle r={CORE_R + 18} fill="none" stroke="var(--core-1)" strokeOpacity={0.25} />
      <circle r={CORE_R + 10} fill="none" stroke="var(--core-1)" strokeOpacity={0.45} strokeDasharray="1.5 7" strokeLinecap="round" className="mm-spin" />
      <circle r={CORE_R} fill="url(#mm-core)" />
      <circle r={CORE_R - 9} fill="none" stroke="rgb(255 255 255 / 0.5)" />
      <text textAnchor="middle" y={-2} className="fill-[#2b1400] text-[20px] font-bold">
        Du
      </text>
      <text textAnchor="middle" y={16} className="fill-[#4a2600] text-[10.5px] font-semibold">
        {working} aktiv
      </text>
    </g>
  );
}

function OrbIcon({ kind }: { kind: MindNode["kind"] }) {
  if (kind === "cc-agent") {
    return (
      <g stroke="#fff" strokeWidth={1.8} fill="none" strokeLinecap="round" strokeLinejoin="round">
        <rect x={-9} y={-7} width={18} height={14} rx={3.5} />
        <path d="M0 -11v4M-3.5 0h.01M3.5 0h.01" />
      </g>
    );
  }
  return (
    <g stroke="#fff" strokeWidth={1.8} fill="none" strokeLinecap="round" strokeLinejoin="round">
      <rect x={-10} y={-8} width={20} height={16} rx={3} />
      <path d="M-5.5 -2.5 -2.5 0 -5.5 2.5M0.5 3.5H5.5" />
    </g>
  );
}

function Orb({ n, selected, accountLabel, stat }: { n: MindNode; selected: boolean; accountLabel: string; stat?: LoadStats }) {
  const c = colorVar(n.color);
  const st = stateInfo[n.state];
  return (
    <g opacity={isFaded(n.state) ? 0.55 : 1}>
      <circle r={ORB_R + 16} fill={c} opacity={isLive(n.state) ? 0.4 : 0.18} filter="url(#mm-halo)" />
      {n.state === "active" && <circle r={ORB_R} fill="none" stroke={c} strokeWidth={2} className="net-ping" />}
      <circle r={ORB_R} fill={`url(#mm-orb-${n.color})`} stroke={c} strokeWidth={1.5} />
      <circle r={ORB_R - 6} fill="none" stroke="rgb(255 255 255 / 0.22)" strokeDasharray={isLive(n.state) ? "2 4" : undefined} className={isLive(n.state) ? "mm-spin" : undefined} />
      <OrbIcon kind={n.kind} />
      <circle cx={ORB_R * 0.72} cy={ORB_R * 0.72} r={5.5} fill={st.dot} stroke="#070b14" strokeWidth={2.5} />
      {selected && <circle r={ORB_R + 7} fill="none" stroke="var(--a-fill)" strokeWidth={2} />}
      <text y={ORB_R + 19} textAnchor="middle" className="fill-slate-50 text-[13px] font-semibold">
        {clip(n.label, 20)}
      </text>
      <text y={ORB_R + 35} textAnchor="middle" className="text-[11px]">
        <tspan fill={c}>{clip(accountLabel, 14)}</tspan>
        {n.tokens > 0 && <tspan className="tnum fill-slate-400">{`  ${formatCompact(n.tokens)} Tokens`}</tspan>}
      </text>
      {stat && (
        <text y={ORB_R + 50} textAnchor="middle" className="tnum fill-slate-400 text-[10.5px]">
          {`${pctOf(stat.load)} ausgelastet`}
          {stat.tokens_per_s !== null && ` · ${stat.tokens_per_s.toLocaleString("de-DE")} Tok/s`}
        </text>
      )}
    </g>
  );
}

function Pill({ n, selected }: { n: MindNode; selected: boolean }) {
  const c = colorVar(n.color);
  const st = stateInfo[n.state];
  const x0 = -PILL_W / 2;
  const right = n.tokens > 0 ? formatCompact(n.tokens) : "";
  return (
    <g opacity={isFaded(n.state) ? 0.5 : 1}>
      {(n.state === "active" || selected) && (
        <rect x={x0 - 3} y={-PILL_H / 2 - 3} width={PILL_W + 6} height={PILL_H + 6} rx={PILL_H / 2 + 3} fill="none"
          stroke={selected ? "var(--a-fill)" : c} strokeWidth={selected ? 2 : 5} opacity={selected ? 1 : 0.45}
          filter={selected ? undefined : "url(#mm-soft)"} />
      )}
      <rect x={x0} y={-PILL_H / 2} width={PILL_W} height={PILL_H} rx={PILL_H / 2} fill="#0b1120" />
      <rect x={x0} y={-PILL_H / 2} width={PILL_W} height={PILL_H} rx={PILL_H / 2} fill={`url(#mm-pill-${n.color})`} stroke={c} strokeOpacity={0.45} />
      <circle cx={x0 + 16} r={3.6} fill={st.dot} style={{ filter: isLive(n.state) ? `drop-shadow(0 0 4px ${st.dot})` : undefined }} />
      {n.state === "active" && <circle cx={x0 + 16} r={3.6} fill="none" stroke={st.dot} strokeWidth={2} className="net-ping" />}
      <text x={x0 + 28} y={n.sublabel ? -2.5 : 0} dy={n.sublabel ? 0 : "0.35em"} className="fill-slate-50 text-[12.5px] font-medium">
        {clip(n.kind === "task" ? `Aufgabe: ${n.label}` : n.label, right ? 15 : 19)}
      </text>
      {n.sublabel && (
        <text x={x0 + 28} y={11.5} className={`text-[10.5px] ${n.state === "active" ? "fill-amber-200" : "fill-slate-400"}`}>
          {clip(n.sublabel, 18)}
        </text>
      )}
      {right && (
        <text x={-x0 - 14} dy="0.35em" textAnchor="end" className="tnum fill-slate-400 text-[10.5px]">
          {right}
        </text>
      )}
    </g>
  );
}

// ------------------------------------------------------------------ Leinwand mit Zoom und Verschieben

interface View {
  k: number;
  x: number;
  y: number;
}

function Canvas({
  map,
  accounts,
  selected,
  onSelect,
  working,
  stats,
}: {
  map: MindMap;
  accounts: AccountInfo[];
  selected: string | null;
  onSelect: (id: string | null) => void;
  working: number;
  stats?: NetworkStats;
}) {
  const [view, setView] = useState<View>({ k: 1, x: 0, y: 0 });
  const drag = useRef<{ x: number; y: number; vx: number; vy: number; moved: boolean } | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const byId = new Map(map.nodes.map((n) => [n.id, n]));
  const accountOf = (n: MindNode) => (n.kind === "cc-agent" ? "Command Center" : (n.account || "ohne Konto"));

  // Mausrad zoomt (nicht-passiver Listener, damit die Seite nicht mitscrollt)
  useEffect(() => {
    const el = svgRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      setView((v) => ({ ...v, k: Math.min(2.5, Math.max(0.5, v.k * (e.deltaY < 0 ? 1.1 : 1 / 1.1))) }));
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, []);

  const vbW = map.width / view.k;
  const vbH = map.height / view.k;
  const vbX = map.minX + (map.width - vbW) / 2 - view.x;
  const vbY = map.minY + (map.height - vbH) / 2 - view.y;

  const down = (e: PointerEvent<SVGSVGElement>) => {
    drag.current = { x: e.clientX, y: e.clientY, vx: view.x, vy: view.y, moved: false };
  };
  const move = (e: PointerEvent<SVGSVGElement>) => {
    const d = drag.current;
    const el = svgRef.current;
    if (!d || !el) return;
    const scale = vbW / el.clientWidth;
    const dx = (e.clientX - d.x) * scale;
    const dy = (e.clientY - d.y) * scale;
    if (Math.abs(dx) + Math.abs(dy) > 3) d.moved = true;
    if (d.moved) setView((v) => ({ ...v, x: d.vx + dx, y: d.vy + dy }));
  };
  const up = () => {
    window.setTimeout(() => (drag.current = null), 0);
  };
  const pick = (id: string) => {
    if (drag.current?.moved) return;
    onSelect(id);
  };
  const key = (e: KeyboardEvent, id: string) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      onSelect(id);
    }
  };

  const zoomBtn = "grid h-9 w-9 place-items-center rounded-lg text-slate-300 hover:bg-slate-800 hover:text-slate-50";
  return (
    <div className="relative">
      <svg
        ref={svgRef}
        viewBox={`${vbX} ${vbY} ${vbW} ${vbH}`}
        className="block h-auto max-h-[74vh] min-h-[420px] w-full cursor-grab touch-none select-none active:cursor-grabbing"
        role="group"
        aria-label="Agentennetz als Mindmap"
        onPointerDown={down}
        onPointerMove={move}
        onPointerUp={up}
        onPointerLeave={up}
      >
        <Defs map={map} />
        {/* Umlaufbahn als Führungslinie */}
        <ellipse rx={map.orbitRx} ry={map.orbitRy} fill="none" stroke="rgb(255 255 255 / 0.06)" strokeDasharray="2 8" />
        <ellipse rx={map.orbitRx * 0.55} ry={map.orbitRy * 0.55} fill="none" stroke="rgb(255 255 255 / 0.04)" />
        {map.nodes.filter((n) => n.depth === 1).map((o) => <Spoke key={`s-${o.id}`} o={o} />)}
        {map.nodes
          .filter((n) => n.depth === 2)
          .map((p) => {
            const o = byId.get(p.parent as string);
            return o ? <Branch key={`b-${p.id}`} o={o} p={p} /> : null;
          })}
        {map.links.map((l) => {
          const a = byId.get(l.from);
          const b = byId.get(l.to);
          return a && b ? <Delegation key={`d-${l.from}-${l.to}`} link={l} a={a} b={b} /> : null;
        })}
        <Core working={working} />
        {map.nodes
          .filter((n) => n.depth > 0)
          .map((n) => (
            <g
              key={n.id}
              transform={`translate(${n.x},${n.y})`}
              role="button"
              tabIndex={0}
              aria-label={`${kindLabel[n.kind]} ${n.label}, ${stateInfo[n.state].label}`}
              aria-pressed={selected === n.id}
              onClick={() => pick(n.id)}
              onKeyDown={(e) => key(e, n.id)}
              className="cursor-pointer outline-none"
            >
              <title>{`${n.label}${n.sublabel ? ` – ${n.sublabel}` : ""}`}</title>
              {n.depth === 1 ? <Orb n={n} selected={selected === n.id} accountLabel={accountOf(n)} stat={statOf(n, stats)} /> : <Pill n={n} selected={selected === n.id} />}
            </g>
          ))}
      </svg>

      {/* Konten als Farbschlüssel */}
      <div className="pointer-events-none absolute top-4 left-4 flex flex-wrap gap-2">
        {accounts.map((a) => (
          <span key={a.label} className="glass flex items-center gap-2 rounded-full border border-slate-800 px-3 py-1 text-xs">
            <span className="h-2.5 w-2.5 rounded-full" style={{ background: colorVar(a.color % 5), boxShadow: `0 0 8px ${colorVar(a.color % 5)}` }} />
            <span className="font-medium text-slate-100">{a.label || "ohne Konto"}</span>
            <span className="text-slate-500">
              {a.working}/{a.sessions}
            </span>
          </span>
        ))}
      </div>

      {/* Werkzeugleiste */}
      <div className="glass absolute top-4 right-4 flex flex-col gap-1 rounded-xl border border-slate-800 p-1">
        <button type="button" className={zoomBtn} aria-label="Vergrößern" onClick={() => setView((v) => ({ ...v, k: Math.min(2.5, v.k * 1.2) }))}>
          +
        </button>
        <button type="button" className={zoomBtn} aria-label="Verkleinern" onClick={() => setView((v) => ({ ...v, k: Math.max(0.5, v.k / 1.2) }))}>
          −
        </button>
        <button type="button" className={`${zoomBtn} text-xs`} aria-label="Ansicht zurücksetzen" onClick={() => setView({ k: 1, x: 0, y: 0 })}>
          ⤢
        </button>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ Details

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-slate-500">{label}</dt>
      <dd className="min-w-0 break-words text-slate-100">{children}</dd>
    </>
  );
}

function Details({ n, all, links, stats }: { n: MindNode; all: MindNode[]; links: NetLink[]; stats?: NetworkStats }) {
  const stat = statOf(n, stats);
  const children = all.filter((x) => x.parent === n.id);
  const byId = new Map(all.map((x) => [x.id, x]));
  const outgoing = links.filter((l) => l.from === n.id);
  const incoming = links.filter((l) => l.to === n.id);
  const tone = { active: "warn", waiting: "bad", error: "bad", idle: "ok", ended: "neutral", offline: "neutral" } as const;
  const usage = n.agent ?? n.session;
  return (
    <div className="space-y-4" aria-label="Details zum Knoten">
      <div>
        <p className="text-xs text-slate-500">{kindLabel[n.kind]}</p>
        <h2 className="mt-0.5 text-lg break-words text-slate-50">{n.label}</h2>
        <div className="mt-1.5">
          <Badge kind={tone[n.state]}>{stateInfo[n.state].label}</Badge>
        </div>
      </div>

      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5 text-sm">
        {n.session && (
          <>
            <Row label="Konto">{n.session.account_label || "ohne Bezeichnung"}</Row>
            {(n.session.account_email ?? n.email) && <Row label="E-Mail">{n.session.account_email ?? n.email}</Row>}
            <Row label="Ordner"><span className="font-mono text-xs">{n.session.cwd ?? "–"}</span></Row>
            {n.kind === "session" && <Row label="Modell">{n.session.model ?? "nicht gemeldet"}</Row>}
            {n.kind === "session" && n.session.status_detail && <Row label="Zustand">{n.session.status_detail}</Row>}
          </>
        )}
        {n.agent && (
          <>
            <Row label="Gerade">
              {n.agent.current_tool ? <span className="font-mono text-amber-200">{n.agent.current_tool}</span> : "kein Werkzeug aktiv"}
            </Row>
            <Row label="Werkzeuge">{formatInt(n.agent.tool_count)} Aufrufe</Row>
            <Row label="Seit">{formatTime(n.agent.started_at)}</Row>
            <Row label="Zuletzt">{formatTime(n.agent.last_event_at)}</Row>
          </>
        )}
        {n.kind === "session" && <Row label="Worker">{children.length}</Row>}
        {n.ccAgent && (
          <>
            <Row label="Anbieter">{n.ccAgent.provider}</Row>
            <Row label="Modell">{n.ccAgent.model ?? "–"}</Row>
            <Row label="Status">{agentStatusLabel[n.ccAgent.status]}</Row>
            {n.ccAgent.status_reason && <Row label="Grund">{n.ccAgent.status_reason}</Row>}
            <Row label="Fähigkeiten">{n.ccAgent.capabilities.join(", ") || "–"}</Row>
          </>
        )}
        {n.task && (
          <>
            <Row label="Status">{taskStatusLabel[n.task.status]}</Row>
            <Row label="Geändert">{formatTime(n.task.updated_at)}</Row>
          </>
        )}
      </dl>

      {(outgoing.length > 0 || incoming.length > 0) && (
        <div className="space-y-1 border-t border-slate-800 pt-3 text-sm">
          <p className="text-slate-500">{outgoing.length > 0 ? "Delegiert an" : "Delegiert von"}</p>
          <ul className="space-y-0.5">
            {[...outgoing.map((l) => [l, l.to] as const), ...incoming.map((l) => [l, l.from] as const)].map(([l, other]) => (
              <li key={`${l.from}-${l.to}`} className="flex items-baseline justify-between gap-2">
                <span className="truncate text-slate-100">{byId.get(other)?.label ?? other}</span>
                <span className="shrink-0 text-xs text-slate-400">
                  {l.taskIds.length} {l.taskIds.length === 1 ? "Aufgabe" : "Aufgaben"}
                  {l.active ? " · läuft" : ""}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {n.agent?.last_message && <p className="text-sm text-slate-400">„{n.agent.last_message}“</p>}

      {stat && (
        <div className="space-y-2 border-t border-slate-800 pt-3" aria-label="Leistung">
          <p className="flex items-baseline justify-between text-sm">
            <span className="text-slate-500">Auslastung (letzte 60 min)</span>
            <span className="tnum font-display text-xl font-semibold text-slate-50">{pctOf(stat.load)}</span>
          </p>
          <div className="h-1.5 overflow-hidden rounded-full bg-slate-800" role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(stat.load * 100)} aria-label="Auslastung">
            <div className="h-full rounded-full bg-amber-400" style={{ width: pctOf(stat.load).replace(" ", "") }} />
          </div>
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5 text-sm">
            <Row label="Durchsatz">{rateOf(stat.tokens_per_s)}</Row>
            <Row label="Letzte 60 min">{rateOf(stat.tokens_per_s_recent)}</Row>
            {stat.runs !== undefined && (
              <>
                <Row label="Läufe">
                  {formatInt(stat.runs)} ({formatInt(stat.succeeded ?? 0)} ok, {formatInt(stat.failed ?? 0)} nicht ok
                  {stat.active ? `, ${stat.active} aktiv` : ""})
                </Row>
                {stat.working_since && <Row label="Arbeitet seit">{formatTime(stat.working_since)}</Row>}
                <Row label="Tokens">
                  {formatInt((stat.input_tokens ?? 0) + (stat.output_tokens ?? 0))} ({formatInt(stat.input_tokens ?? 0)} ein,{" "}
                  {formatInt(stat.output_tokens ?? 0)} aus)
                </Row>
                {stat.cost !== null && stat.cost !== undefined && (
                  <Row label="Kosten">
                    {stat.cost.toLocaleString("de-DE")} {stat.currency}
                  </Row>
                )}
              </>
            )}
          </dl>
          <p className="text-xs text-slate-500">
            {n.ccAgent
              ? "Durchsatz: Ausgabe-Tokens je Sekunde Laufzeit (inkl. Laden des Modells)."
              : "Durchsatz: Ausgabe-Tokens je Sekunde API-Aufrufzeit laut Claude Code."}
          </p>
        </div>
      )}

      {usage && usage.api_request_count > 0 && (
        <div className="space-y-2 border-t border-slate-800 pt-3">
          <p className="flex items-baseline justify-between text-sm">
            <span className="text-slate-500">Tokens</span>
            <span className="tnum font-display text-xl font-semibold text-slate-50" title={`${formatInt(totalOf(usage))} Tokens`}>
              {formatInt(totalOf(usage))}
            </span>
          </p>
          <UsageBar totals={usage} />
          <p className="text-xs text-slate-500">
            {formatInt(usage.api_request_count)} API-Aufrufe, <Cost totals={usage} />
          </p>
        </div>
      )}

      <div className="flex flex-wrap gap-3 text-sm">
        {n.session && (
          <Link className="font-medium text-sky-300 hover:underline" to={`/claude-code?sitzung=${encodeURIComponent(n.session.id)}`}>
            Sitzung öffnen
          </Link>
        )}
        {n.ccAgent && (
          <Link className="font-medium text-sky-300 hover:underline" to="/agents">
            Agent verwalten
          </Link>
        )}
        {n.task && (
          <Link className="font-medium text-sky-300 hover:underline" to={`/tasks/${n.task.id}`}>
            Aufgabe öffnen
          </Link>
        )}
      </div>
    </div>
  );
}

function Legend() {
  const items: NodeState[] = ["active", "waiting", "idle", "ended"];
  return (
    <ul className="flex flex-wrap items-center gap-x-5 gap-y-1 text-xs text-slate-400">
      {items.map((s) => (
        <li key={s} className="flex items-center gap-1.5">
          <span className="h-2.5 w-2.5 rounded-full" style={{ background: stateInfo[s].dot, boxShadow: `0 0 6px ${stateInfo[s].dot}` }} />
          {s === "ended" ? "beendet / offline" : stateInfo[s].label}
        </li>
      ))}
      <li className="flex items-center gap-1.5">
        <svg width="26" height="8" aria-hidden="true">
          <path d="M1,4 H25" stroke="var(--a-fill)" strokeWidth={1.6} strokeDasharray="5 4" />
        </svg>
        Claude Code delegiert
      </li>
      <li className="text-slate-500">Kugel: Sitzung oder Agent, Kapsel: Worker, Farbe: Konto. Mausrad zoomt, Ziehen verschiebt.</li>
    </ul>
  );
}

export function Network() {
  const [activeOnly, setActiveOnly] = useState(true);
  const [selected, setSelected] = useState<string | null>(null);
  const accounts = useLiveQuery(() => api.claudeAccounts());
  const sessions = useLiveQuery(() => api.observedSessions(activeOnly), [activeOnly]);
  const agents = useLiveQuery(api.agents);
  const tasks = useLiveQuery(() => api.tasks());
  const stats = useLiveQuery(api.networkStats);

  const { map, net } = useMemo(() => {
    const built = buildNetwork(accounts.data, sessions.data ?? [], agents.data ?? [], tasks.data ?? []);
    return { net: built, map: layoutMindmap(built) };
  }, [accounts.data, sessions.data, agents.data, tasks.data]);

  const placed = map.nodes;
  const current = placed.find((n) => n.id === selected) ?? null;
  const workers = placed.filter((n) => n.kind !== "user" && n.kind !== "task");
  const working = workers.filter((n) => n.state === "active").length;

  return (
    <>
      <PageHeader
        title="Agentennetz"
        actions={
          <label className="glass flex items-center gap-2 rounded-lg border border-slate-800 px-3 py-1.5 text-xs text-slate-300">
            <input type="checkbox" checked={activeOnly} onChange={(e) => setActiveOnly(e.target.checked)} /> nur offene Sitzungen
          </label>
        }
      >
        {workers.length === 0 ? "Noch keine Agenten gemeldet." : `${working} von ${workers.length} Agenten arbeiten gerade.`}
      </PageHeader>
      <ErrorBox error={sessions.error ?? agents.error} />
      <div>
        <section
          aria-label="Agentennetz"
          className="glass relative overflow-hidden rounded-2xl border border-slate-800"
          style={{
            backgroundImage:
              "radial-gradient(55% 55% at 50% 50%, rgb(255 154 46 / 0.07), transparent 70%), radial-gradient(rgb(255 255 255 / 0.05) 1px, transparent 1px)",
            backgroundSize: "auto, 26px 26px",
          }}
        >
          {sessions.data && placed.length <= 1 ? (
            <div className="grid min-h-[460px] place-items-center p-8">
              <Empty>
                Noch nichts zu zeigen. Sobald du Claude Code mit eingerichteter Anbindung nutzt oder im Command Center Agenten
                anlegst, erscheinen sie hier. <Link className="text-sky-300 underline" to="/claude-code#konten">Anbindung einrichten</Link>
              </Empty>
            </div>
          ) : (
            <Canvas map={map} accounts={net.accounts} selected={selected} onSelect={setSelected} working={working} stats={stats.data ?? undefined} />
          )}
          <div className="border-t border-slate-800/70 px-4 py-3">
            <Legend />
          </div>
          {current && (
          <aside
            className={`glass z-10 m-4 rounded-2xl border border-slate-700 p-5 md:absolute md:top-14 md:m-0 md:max-h-[calc(100%-6.5rem)] md:w-80 md:overflow-y-auto ${
              current.x > 0 ? "md:left-4" : "md:right-20"
            }`}
          >
            <button
              type="button"
              onClick={() => setSelected(null)}
              className="float-right -mt-1 rounded-md px-2 py-0.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
              aria-label="Details schließen"
            >
              ✕
            </button>
            <Details n={current} all={placed} links={map.links} stats={stats.data ?? undefined} />
          </aside>
          )}
        </section>
      </div>
    </>
  );
}
