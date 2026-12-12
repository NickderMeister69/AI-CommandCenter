import { act, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { LiveProvider } from "./LiveProvider";
import { useLive } from "./live";

let emit: () => void;
vi.mock("./api/events", () => ({
  useEventStream: (onEvent: () => void) => {
    emit = onEvent;
    return { events: [], state: "live" };
  },
}));

afterEach(() => vi.useRealTimers());

function Revision() {
  return <p>{useLive().revision}</p>;
}

it("bündelt eine Ereignisflut und lädt trotz Dauerfeuer regelmäßig neu", () => {
  vi.useFakeTimers();
  render(
    <LiveProvider>
      <Revision />
    </LiveProvider>,
  );
  act(() => {
    for (let i = 0; i < 1000; i++) emit();
    vi.advanceTimersByTime(500);
  });
  expect(screen.getByRole("paragraph").textContent).toBe("1");
  act(() => {
    for (let i = 0; i < 10; i++) {
      emit();
      vi.advanceTimersByTime(100);
    }
  });
  expect(screen.getByRole("paragraph").textContent).toBe("3");
});
