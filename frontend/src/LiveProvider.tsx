import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { useEventStream } from "./api/events";
import { LiveContext } from "./live";

const REFRESH_MS = 500;

export function LiveProvider({ children }: { children: ReactNode }) {
  const [revision, setRevision] = useState(0);
  const pending = useRef<ReturnType<typeof setTimeout>>(undefined);
  // Gebündelt: sonst verwirft jede neue Revision die noch laufenden Abfragen und die Seite bleibt stehen.
  const onEvent = useCallback(() => {
    pending.current ??= setTimeout(() => {
      pending.current = undefined;
      setRevision((r) => r + 1);
    }, REFRESH_MS);
  }, []);
  useEffect(() => () => clearTimeout(pending.current), []);
  const { events, state } = useEventStream(onEvent);
  return <LiveContext.Provider value={{ events, state, revision }}>{children}</LiveContext.Provider>;
}
