// Hilfsfunktionen für Claude-Code-Konten und -Verbrauch (ohne Komponenten).
import type { ClaudeProfile, UsageTotals } from "./api/types";
import type { Tone } from "./components/ui";

export type Totals = Pick<
  UsageTotals,
  "input_tokens" | "output_tokens" | "cache_read_tokens" | "cache_creation_tokens" | "cost_usd_micros" | "api_request_count"
> & { cost_complete?: boolean };

export function totalOf(t: Totals): number {
  return t.input_tokens + t.output_tokens + t.cache_read_tokens + t.cache_creation_tokens;
}

export function authTone(p: ClaudeProfile): Tone {
  if (p.auth.state === "logged_in") return "ok";
  if (p.auth.state === "logged_out") return "bad";
  return "neutral";
}

export function authText(p: ClaudeProfile): string {
  const a = p.auth;
  if (a.state === "logged_in") return a.email ?? p.activity.last_seen_email ?? "angemeldet";
  if (a.state === "logged_out") return "nicht angemeldet";
  if (a.state === "unavailable") return "Claude Code nicht gefunden";
  return "Anmeldung unbekannt";
}


/** Kürzel für Avatare: zwei Buchstaben, damit z. B. „privat“ und „petaFuel“ unterscheidbar bleiben. */
export function initials(label: string): string {
  const clean = label.trim();
  if (!clean) return "?";
  return clean.slice(0, 1).toUpperCase() + clean.slice(1, 2).toLowerCase();
}
