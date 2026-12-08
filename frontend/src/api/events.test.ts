import { describe, expect, it } from "vitest";
import { backoffMs, mergeEvents } from "./events";
import type { AiccEvent } from "./types";

const ev = (id: number): AiccEvent => ({
  id, created_at: "", type: "x", actor_kind: "system", actor_id: null, task_id: null, agent_id: null, data: {},
});

describe("backoffMs", () => {
  it("verdoppelt und begrenzt auf 15 s", () => {
    expect([0, 1, 2, 3, 10].map(backoffMs)).toEqual([1000, 2000, 4000, 8000, 15000]);
  });
});

describe("mergeEvents", () => {
  it("entfernt Duplikate und sortiert nach ID", () => {
    expect(mergeEvents([ev(1), ev(3)], [ev(2), ev(3)]).map((e) => e.id)).toEqual([1, 2, 3]);
  });
  it("behält nur die neuesten max Einträge", () => {
    expect(mergeEvents([ev(1), ev(2)], [ev(3)], 2).map((e) => e.id)).toEqual([2, 3]);
  });
});
