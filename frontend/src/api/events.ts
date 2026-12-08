import { useEffect, useRef, useState } from "react";
import type { AiccEvent } from "./types";

export type StreamState = "connecting" | "live" | "reconnecting";

/** Wartezeit bis zum nächsten Verbindungsversuch: 1 s, 2 s, 4 s … höchstens 15 s. */
export function backoffMs(attempt: number): number {
  return Math.min(15_000, 1000 * 2 ** Math.max(0, attempt));
}

/** Fügt neue Ereignisse ein, ohne Duplikate, aufsteigend nach ID, begrenzt auf `max`. */
export function mergeEvents(current: AiccEvent[], incoming: AiccEvent[], max = 500): AiccEvent[] {
  if (incoming.length === 0) return current;
  const seen = new Set(current.map((e) => e.id));
  const merged = [...current];
  for (const e of incoming) {
    if (!seen.has(e.id)) {
      merged.push(e);
      seen.add(e.id);
    }
  }
  merged.sort((a, b) => a.id - b.id);
  return merged.length > max ? merged.slice(merged.length - max) : merged;
}

function isEvent(payload: unknown): payload is AiccEvent {
  return (
    typeof payload === "object" &&
    payload !== null &&
    typeof (payload as { id?: unknown }).id === "number" &&
    typeof (payload as { type?: unknown }).type === "string"
  );
}

function wsUrl(afterId: number | null): string {
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  const qs = afterId !== null ? `?after_id=${afterId}` : "";
  return `${proto}://${window.location.host}/ws/events${qs}`;
}

/**
 * Live-Ereignisstrom des Backends. Nach Verbindungsabbruch wird mit `after_id`
 * neu verbunden, sodass keine Ereignisse verloren gehen.
 */
export function useEventStream(onEvent?: (e: AiccEvent) => void) {
  const [events, setEvents] = useState<AiccEvent[]>([]);
  const [state, setState] = useState<StreamState>("connecting");
  const lastId = useRef<number | null>(null);
  const handler = useRef(onEvent);

  useEffect(() => {
    handler.current = onEvent;
  }, [onEvent]);

  useEffect(() => {
    let ws: WebSocket | null = null;
    let attempt = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let closed = false;

    const connect = () => {
      // Beim ersten Verbinden die letzten Ereignisse nachladen (after_id=0 → alles, Backend begrenzt).
      ws = new WebSocket(wsUrl(lastId.current ?? 0));
      ws.onmessage = (msg) => {
        let payload: unknown;
        try {
          payload = JSON.parse(String(msg.data));
        } catch {
          return;
        }
        const type = (payload as { type?: string }).type;
        if (type === "stream.ready") {
          attempt = 0;
          setState("live");
          return;
        }
        if (type === "stream.overflow") {
          // Verbindung neu aufbauen; after_id liefert das Verpasste nach.
          ws?.close();
          return;
        }
        if (isEvent(payload)) {
          const ev = payload;
          lastId.current = Math.max(lastId.current ?? 0, ev.id);
          setEvents((cur) => mergeEvents(cur, [ev]));
          handler.current?.(ev);
        }
      };
      ws.onclose = () => {
        if (closed) return;
        setState("reconnecting");
        timer = setTimeout(connect, backoffMs(attempt++));
      };
    };

    connect();
    return () => {
      closed = true;
      if (timer) clearTimeout(timer);
      ws?.close();
    };
  }, []);

  return { events, state };
}
