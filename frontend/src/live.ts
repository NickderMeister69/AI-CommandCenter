import { createContext, useContext, useEffect, useState } from "react";
import type { StreamState } from "./api/events";
import type { AiccEvent } from "./api/types";

export interface LiveContextValue {
  events: AiccEvent[];
  state: StreamState;
  /** Steigt bei jedem Ereignis – Seiten laden damit ihre Daten neu. */
  revision: number;
}

export const LiveContext = createContext<LiveContextValue>({ events: [], state: "connecting", revision: 0 });

export function useLive() {
  return useContext(LiveContext);
}

/** Lädt Daten und lädt sie neu, sobald ein Ereignis eintrifft. */
export function useLiveQuery<T>(load: () => Promise<T>, deps: unknown[] = []) {
  const { revision } = useLive();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [manual, setManual] = useState(0);

  useEffect(() => {
    let active = true;
    load()
      .then((d) => {
        if (active) {
          setData(d);
          setError(null);
        }
      })
      .catch((e: unknown) => {
        if (active) setError(e);
      });
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [revision, manual, ...deps]);

  return { data, error, reload: () => setManual((m) => m + 1) };
}
