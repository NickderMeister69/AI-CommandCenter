// Aufbau und Anordnung des Agentennetzes als Mindmap (ohne Komponenten, testbar).
//
// Ebene 0: „Du“ (Kern). Ebene 1: Kugeln – je laufende Claude-Code-Sitzung (Haupt-Agent) und je Agent des
// Command Centers. Ebene 2: Kapseln – Subagenten (Worker) einer Sitzung bzw. die aktuelle Aufgabe eines Agenten.
// Das Konto ist keine eigene Ebene, sondern die Farbe der Kugel (gleiche Farbe = gleiches Konto).
// Kanten zeigen nur gemeldete Beziehungen. Delegationslinien (Sitzung → Agent) entstehen nur aus
// tatsächlichen Aufrufen der MCP-Werkzeuge des Command Centers.
import type { Agent, ClaudeAccounts, ObservedAgent, ObservedSession, ObservedStatus, Task } from "./api/types";
import { totalOf } from "./claude";

export type NodeKind = "user" | "session" | "subagent" | "cc-agent" | "task";
export type NodeState = "active" | "waiting" | "idle" | "ended" | "error" | "offline";

export interface NetNode {
  id: string;
  kind: NodeKind;
  label: string;
  sublabel?: string;
  state: NodeState;
  tokens: number;
  parent: string | null;
  /** Farbgruppe: Konto (Sitzungen) bzw. „Command Center“ */
  group: string;
  session?: ObservedSession;
  agent?: ObservedAgent;
  ccAgent?: Agent;
  task?: Task;
  account?: string;
  email?: string | null;
}

export interface AccountInfo {
  label: string;
  email: string | null;
  color: number;
  sessions: number;
  working: number;
}

/** Gemeldete Delegation: eine Claude-Code-Sitzung (oder ihr Subagent) arbeitet über den MCP-Server mit
 *  einem Agenten des Command Centers. Quelle: Hook-Meldungen der eigenen Werkzeuge (mcp__aicc__…). */
export interface NetLink {
  from: string;
  to: string;
  taskIds: string[];
  /** Aufgabe läuft gerade (Agent arbeitet daran) */
  active: boolean;
}

export interface Network {
  nodes: NetNode[];
  accounts: AccountInfo[];
  links: NetLink[];
}

export const CC_GROUP = "\u0000command-center";

const observedState: Record<ObservedStatus, NodeState> = {
  active: "active",
  waiting_user: "waiting",
  idle: "idle",
  ended: "ended",
  error: "error",
};

function folderName(path: string | null): string {
  if (!path) return "Sitzung";
  const parts = path.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] ?? path;
}

export function buildNetwork(
  accounts: ClaudeAccounts | null,
  sessions: ObservedSession[],
  agents: Agent[],
  tasks: Task[],
): Network {
  const nodes: NetNode[] = [
    { id: "user", kind: "user", label: "Du", state: "idle", tokens: 0, parent: null, group: "" },
  ];

  // Konten in stabiler Reihenfolge: angelegte Profile, dann Bezeichnungen, die nur in Sitzungen vorkommen
  const order: string[] = [];
  const emails = new Map<string, string | null>();
  for (const p of accounts?.profiles ?? []) {
    order.push(p.label);
    emails.set(p.label, p.auth.email ?? p.activity.last_seen_email);
  }
  for (const s of sessions) {
    if (!order.includes(s.account_label)) order.push(s.account_label);
    if (!emails.get(s.account_label) && s.account_email) emails.set(s.account_label, s.account_email);
  }

  const info: AccountInfo[] = order.map((label, i) => ({
    label,
    email: emails.get(label) ?? null,
    color: i,
    sessions: 0,
    working: 0,
  }));

  // Sitzungen nach Konto gruppiert, damit gleiche Farben nebeneinander liegen
  for (const acc of info) {
    for (const s of sessions.filter((x) => x.account_label === acc.label)) {
      const main = s.agents.find((a) => a.agent_id === "main");
      const state = observedState[main?.status ?? s.status];
      acc.sessions += 1;
      if (state === "active") acc.working += 1;
      const sid = `ses:${s.id}`;
      nodes.push({
        id: sid,
        kind: "session",
        label: folderName(s.cwd),
        sublabel: main?.current_tool ?? undefined,
        state,
        tokens: main ? totalOf(main) : totalOf(s),
        parent: "user",
        group: acc.label,
        session: s,
        agent: main,
        account: acc.label,
        email: s.account_email ?? acc.email,
      });
      for (const a of s.agents.filter((x) => x.agent_id !== "main")) {
        nodes.push({
          id: `sub:${s.id}:${a.agent_id}`,
          kind: "subagent",
          label: a.agent_type,
          sublabel: a.current_tool ?? undefined,
          state: observedState[a.status],
          tokens: totalOf(a),
          parent: sid,
          group: acc.label,
          session: s,
          agent: a,
          account: acc.label,
        });
      }
    }
  }

  for (const a of agents) {
    const busy = a.status === "busy" || a.status === "reviewing";
    const id = `cc:${a.id}`;
    nodes.push({
      id,
      kind: "cc-agent",
      label: a.name,
      sublabel: a.provider,
      state: busy ? "active" : a.status === "error" ? "error" : a.status === "offline" || !a.enabled ? "offline" : "idle",
      tokens: 0,
      parent: "user",
      group: CC_GROUP,
      ccAgent: a,
    });
    const task = tasks.find((t) => t.id === a.current_task_id);
    if (task) {
      nodes.push({
        id: `task:${task.id}`,
        kind: "task",
        label: task.title,
        state: busy ? "active" : "idle",
        tokens: 0,
        parent: id,
        group: CC_GROUP,
        task,
      });
    }
  }
  return { nodes, accounts: info, links: delegationLinks(nodes, sessions, agents, tasks) };
}

function delegationLinks(nodes: NetNode[], sessions: ObservedSession[], agents: Agent[], tasks: Task[]): NetLink[] {
  const ids = new Set(nodes.map((n) => n.id));
  const links = new Map<string, NetLink>();
  for (const s of sessions) {
    for (const d of s.delegations ?? []) {
      const task = tasks.find((t) => t.id === d.task_id);
      if (!task?.responsible_agent_id) continue;
      const to = `cc:${task.responsible_agent_id}`;
      const sub = `sub:${s.id}:${d.agent_id}`;
      const from = d.agent_id !== "main" && ids.has(sub) ? sub : `ses:${s.id}`;
      if (!ids.has(to) || !ids.has(from)) continue;
      const agent = agents.find((a) => a.id === task.responsible_agent_id);
      const active = task.status === "in_progress" && agent?.current_task_id === task.id && agent.status === "busy";
      const key = `${from}>${to}`;
      const link = links.get(key) ?? { from, to, taskIds: [], active: false };
      link.taskIds.push(task.id);
      link.active ||= active;
      links.set(key, link);
    }
  }
  return [...links.values()];
}

// ------------------------------------------------------------------ Anordnung

export interface MindNode extends NetNode {
  x: number;
  y: number;
  w: number;
  h: number;
  depth: number;
  side: -1 | 0 | 1;
  /** Farbindex (0–5) der Gruppe; -1 für den Kern */
  color: number;
}

export interface MindMap {
  nodes: MindNode[];
  links: NetLink[];
  minX: number;
  minY: number;
  width: number;
  height: number;
  orbitRx: number;
  orbitRy: number;
}

export const CORE_R = 46;
export const ORB_R = 30;
export const PILL_W = 176;
export const PILL_H = 34;
const PILL_STEP = 44; // senkrechter Abstand der Kapseln
const PILL_GAP = 70; // Abstand Kugelrand → Kapsel
const ORBIT_RY = 200;
const ORBIT_RX = 300;
const ORB_BLOCK = 92; // Platzbedarf einer Kugel mit Beschriftung (senkrecht)
const SEP = 28; // Mindestabstand zwischen den Ästen einer Seite

/**
 * Symmetrische Mindmap: Kern in der Mitte, Kugeln gleichmäßig auf einer elliptischen Umlaufbahn
 * (rechts und links abwechselnd, gleiche Gruppen nebeneinander), Kapseln als ordentliche Spalte an der
 * Außenseite ihrer Kugel. Überlappen sich Äste einer Seite, werden sie senkrecht auseinandergeschoben.
 */
export function layoutMindmap(net: Network): MindMap {
  const root = net.nodes.find((n) => n.parent === null);
  const empty = { nodes: [], links: [], minX: 0, minY: 0, width: 0, height: 0, orbitRx: ORBIT_RX, orbitRy: ORBIT_RY };
  if (!root) return empty;
  const colorOf = (g: string) => {
    if (g === CC_GROUP) return 5;
    const i = net.accounts.findIndex((a) => a.label === g);
    return i < 0 ? 0 : i % 5;
  };
  const orbs = net.nodes.filter((n) => n.parent === root.id);
  const kidsOf = (id: string) => net.nodes.filter((n) => n.parent === id);

  // Verteilung: Kugeln der Reihe nach abwechselnd rechts/links, aber jede Seite füllt sich von oben nach unten
  const right: NetNode[] = [];
  const left: NetNode[] = [];
  const weight = (n: NetNode) => Math.max(ORB_BLOCK, kidsOf(n.id).length * PILL_STEP);
  let wr = 0;
  let wl = 0;
  for (const o of orbs) {
    if (wr <= wl) {
      right.push(o);
      wr += weight(o);
    } else {
      left.push(o);
      wl += weight(o);
    }
  }

  const placed: MindNode[] = [{ ...root, x: 0, y: 0, w: CORE_R * 2, h: CORE_R * 2, depth: 0, side: 0, color: -1 }];
  for (const [side, list] of [
    [1, right],
    [-1, left],
  ] as const) {
    const blocks: { nodes: MindNode[]; top: number; bottom: number }[] = [];
    list.forEach((o, j) => {
      // gleichmäßig zwischen -60° und 60° (bei einer Kugel genau waagrecht)
      const deg = list.length === 1 ? 0 : -60 + (120 * j) / (list.length - 1);
      const rad = (deg * Math.PI) / 180;
      const ox = side * Math.cos(rad) * ORBIT_RX;
      const oy = Math.sin(rad) * ORBIT_RY;
      const color = colorOf(o.group);
      const block: MindNode[] = [{ ...o, x: ox, y: oy, w: ORB_R * 2, h: ORB_R * 2, depth: 1, side, color }];
      const kids = kidsOf(o.id);
      const px = ox + side * (ORB_R + PILL_GAP + PILL_W / 2);
      kids.forEach((k, i) => {
        const py = oy + (i - (kids.length - 1) / 2) * PILL_STEP;
        block.push({ ...k, x: px, y: py, w: PILL_W, h: PILL_H, depth: 2, side, color });
      });
      const top = Math.min(oy - ORB_BLOCK / 2, ...block.slice(1).map((p) => p.y - PILL_H / 2));
      const bottom = Math.max(oy + ORB_BLOCK / 2, ...block.slice(1).map((p) => p.y + PILL_H / 2));
      blocks.push({ nodes: block, top, bottom });
    });
    // Äste entzerren (von oben nach unten), danach die Seite wieder um die Mitte zentrieren
    for (let i = 1; i < blocks.length; i++) {
      const prev = blocks[i - 1];
      const cur = blocks[i];
      if (!prev || !cur) continue;
      const shift = prev.bottom + SEP - cur.top;
      if (shift > 0) {
        for (const p of cur.nodes) p.y += shift;
        cur.top += shift;
        cur.bottom += shift;
      }
    }
    const first = blocks[0];
    const last = blocks[blocks.length - 1];
    if (first && last) {
      const extra = (first.top + last.bottom) / 2;
      // nur verschieben, wenn entzerrt wurde (sonst ist die Seite bereits symmetrisch)
      for (const b of blocks) for (const p of b.nodes) p.y -= extra;
      placed.push(...blocks.flatMap((b) => b.nodes));
    }
  }

  const pad = 40;
  const padX = 72; // Platz für Kontochips und Werkzeugleiste am Rand
  const minX = Math.min(-ORBIT_RX - ORB_R, ...placed.map((p) => p.x - p.w / 2)) - padX;
  const maxX = Math.max(ORBIT_RX + ORB_R, ...placed.map((p) => p.x + p.w / 2)) + padX;
  const minY = Math.min(-ORBIT_RY - ORB_R, ...placed.map((p) => p.y - p.h / 2 - (p.depth === 1 ? 4 : 0))) - pad;
  const maxY = Math.max(ORBIT_RY + ORB_R, ...placed.map((p) => p.y + p.h / 2 + (p.depth === 1 ? 44 : 0))) + pad;
  return { nodes: placed, links: net.links, minX, minY, width: maxX - minX, height: maxY - minY, orbitRx: ORBIT_RX, orbitRy: ORBIT_RY };
}
