import type {
  LevelSource,
  ReleaseLevel,
  AgentStatus,
  CheckStatus,
  MeasurementQuality,
  MessageType,
  ObservedStatus,
  ProjectStatus,
  RiskLevel,
  TaskComplexity,
  RunStatus,
  FailureKind,
  RoutingDecisionKind,
  SessionPhase,
  SessionState,
  TaskCategory,
  TaskPriority,
  TaskStatus,
} from "./api/types";

export const agentStatusLabel: Record<AgentStatus, string> = {
  offline: "Offline",
  connecting: "Verbinden",
  ready: "Bereit",
  waiting: "Wartend",
  busy: "Beschäftigt",
  reviewing: "Prüfung",
  error: "Fehler",
  paused: "Pausiert",
  stopped: "Gestoppt",
};

export const taskStatusLabel: Record<TaskStatus, string> = {
  new: "Neu",
  planned: "Geplant",
  waiting: "Wartend",
  assigned: "Zugewiesen",
  in_progress: "In Bearbeitung",
  blocked: "Blockiert",
  in_review: "In Prüfung",
  succeeded: "Erfolgreich abgeschlossen",
  failed: "Fehlgeschlagen",
  cancelled: "Abgebrochen",
};

export const categoryLabel: Record<TaskCategory, string> = {
  programming: "Programmierung",
  debugging: "Debugging",
  research: "Recherche",
  documentation: "Dokumentation",
  log_analysis: "Log-Analyse",
  architecture: "Architektur",
  testing: "Testentwicklung",
  automation: "Automatisierung",
  other: "Sonstiges",
};

export const levelLabel: Record<ReleaseLevel, string> = {
  locked: "gesperrt",
  assisted: "assistierend",
  review: "eigenständig mit Review",
  autonomous: "eigenständig",
};

export const levelSourceLabel: Record<LevelSource, string> = {
  default: "Startwert",
  benchmark: "Benchmark",
  performance: "Abstufung (echte Aufgaben)",
  user: "Benutzer",
};

export const riskLabel: Record<RiskLevel, string> = {
  low: "niedrig",
  medium: "mittel",
  high: "hoch",
  critical: "kritisch",
};

export const complexityLabel: Record<TaskComplexity, string> = {
  simple: "einfach",
  normal: "normal",
  complex: "komplex",
};

export const priorityLabel: Record<TaskPriority, string> = {
  low: "niedrig",
  normal: "normal",
  high: "hoch",
  critical: "kritisch",
};

export const checkStatusLabel: Record<CheckStatus, string> = {
  pending: "offen",
  passed: "bestanden",
  failed: "fehlgeschlagen",
  skipped: "übersprungen",
  error: "Fehler",
};

export const messageTypeLabel: Record<MessageType, string> = {
  instruction: "Anweisung",
  question: "Rückfrage",
  answer: "Antwort",
  finding: "Erkenntnis",
  result: "Ergebnis",
  handover: "Übergabe",
  status: "Status",
  note: "Notiz",
};

export const failureKindLabel: Record<FailureKind, string> = {
  spawn_failed: "Start fehlgeschlagen",
  exit_nonzero: "Exitcode ungleich 0",
  timed_out: "Zeitlimit",
  interrupted: "unterbrochen",
  internal_error: "interner Fehler",
  cancelled: "abgebrochen",
};

export const decisionLabel: Record<RoutingDecisionKind, string> = {
  delegate: "Delegieren",
  self: "Selbst (Fallback)",
  decompose: "Zerlegen",
  ask: "Rückfrage",
};

export const modelHintLabel = { local: "lokales Modell", sonnet: "Sonnet", opus: "Opus" } as const;

export const runStatusLabel: Record<RunStatus, string> = {
  queued: "wartet auf Start",
  running: "läuft",
  succeeded: "beendet (Exitcode 0)",
  failed: "fehlgeschlagen",
  timed_out: "Zeitlimit überschritten",
  cancelled: "abgebrochen",
  interrupted: "unterbrochen (Neustart)",
};

/**
 * Zerlegt eine Befehlszeile in Programm + Argumente (ohne Shell). Anführungszeichen gruppieren,
 * Backslashes bleiben erhalten (Windows-Pfade).
 */
export function splitCommand(line: string): string[] {
  const parts: string[] = [];
  let current = "";
  let quote: '"' | "'" | null = null;
  let started = false;
  for (const ch of line.trim()) {
    if (quote) {
      if (ch === quote) quote = null;
      else current += ch;
    } else if (ch === '"' || ch === "'") {
      quote = ch;
      started = true;
    } else if (/\s/.test(ch)) {
      if (started) {
        parts.push(current);
        current = "";
        started = false;
      }
    } else {
      current += ch;
      started = true;
    }
  }
  if (quote) throw new Error("Nicht geschlossenes Anführungszeichen in der Befehlszeile.");
  if (started) parts.push(current);
  return parts;
}

/** Gegenstück zu splitCommand – für die Anzeige gespeicherter Befehle im Bearbeitungsfeld. */
export function joinCommand(argv: string[]): string {
  return argv
    .map((a) => {
      if (a !== "" && !/[\s"']/.test(a)) return a;
      // Ein Anführungszeichen wählen, das im Argument nicht vorkommt.
      return a.includes('"') ? `'${a}'` : `"${a}"`;
    })
    .join(" ");
}

export const qualityLabel: Record<MeasurementQuality, string> = {
  measured: "exakt gemessen",
  provider_reported: "vom Anbieter gemeldet",
  calculated: "berechnet",
  estimated: "geschätzt",
  unavailable: "nicht verfügbar",
};

/** Folgestatus, die der Benutzer auslösen kann (spiegelt domain/task_state.py). */
export const nextStatuses: Record<TaskStatus, TaskStatus[]> = {
  new: ["planned", "waiting", "cancelled"],
  planned: ["waiting", "cancelled"],
  waiting: ["planned", "cancelled"],
  assigned: ["in_progress", "waiting", "planned", "cancelled"],
  in_progress: ["in_review", "blocked", "waiting", "failed", "cancelled"],
  blocked: ["in_progress", "failed", "cancelled"],
  in_review: ["succeeded", "in_progress", "failed", "cancelled"],
  failed: ["planned", "cancelled"],
  succeeded: [],
  cancelled: [],
};

export const reasonRequired = new Set<TaskStatus>(["failed", "cancelled", "blocked"]);

export function formatTime(iso: string | null): string {
  if (!iso) return "–";
  return new Date(iso).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "medium" });
}

export const projectStatusLabel: Record<ProjectStatus, string> = {
  active: "aktiv",
  archived: "archiviert",
};

export const observedLabel: Record<ObservedStatus, string> = {
  active: "arbeitet",
  waiting_user: "wartet auf dich",
  idle: "bereit",
  ended: "beendet",
  error: "Fehler",
};

export const sessionPhaseLabel: Record<SessionPhase, string> = {
  exists: "Existiert",
  active: "Aktiv",
  request: "Anfrage läuft",
  inference: "Inferenz läuft",
  ended: "Beendet",
  stale: "Veraltet",
};

/** Abgeleiteter Zustand als Text; geschätzte Zustände sind als solche markiert (ADR 0025). */
export function sessionStateText(state: SessionState | null | undefined): string {
  if (!state) return "nicht verfügbar";
  return state.basis === "estimated" ? `${sessionPhaseLabel[state.phase]} (geschätzt)` : sessionPhaseLabel[state.phase];
}

const intFmt = new Intl.NumberFormat("de-DE");
const compactFmt = new Intl.NumberFormat("de-DE", { notation: "compact", maximumFractionDigits: 1 });

/** Ganze Zahl mit Tausenderpunkten, z. B. 12.480. */
export function formatInt(n: number): string {
  return intFmt.format(n);
}

/** Kurzform für große Tokenzahlen, z. B. 1,2 Mio. – exakter Wert gehört in den title. */
export function formatCompact(n: number): string {
  return n < 10000 ? intFmt.format(n) : compactFmt.format(n);
}

/** Geschätzte Kosten aus Millionstel US-Dollar. */
export function formatUsd(micros: number): string {
  const usd = micros / 1_000_000;
  const digits = usd !== 0 && usd < 0.1 ? 4 : 2;
  return `${usd.toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: digits })} $`;
}

export const usageKinds = [
  { key: "input_tokens", label: "Eingabe", color: "bg-use-input" },
  { key: "output_tokens", label: "Ausgabe", color: "bg-use-output" },
  { key: "cache_read_tokens", label: "Cache gelesen", color: "bg-use-cache-read" },
  { key: "cache_creation_tokens", label: "Cache geschrieben", color: "bg-use-cache-write" },
] as const;
