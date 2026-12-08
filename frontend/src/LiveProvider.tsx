import { useCallback, useState, type ReactNode } from "react";
import { useEventStream } from "./api/events";
import { LiveContext } from "./live";

export function LiveProvider({ children }: { children: ReactNode }) {
  const [revision, setRevision] = useState(0);
  const onEvent = useCallback(() => setRevision((r) => r + 1), []);
  const { events, state } = useEventStream(onEvent);
  return <LiveContext.Provider value={{ events, state, revision }}>{children}</LiveContext.Provider>;
}
