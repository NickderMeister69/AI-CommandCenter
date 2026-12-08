import { describe, expect, it } from "vitest";
import { summarize } from "./summary";
import { agentFixture, taskFixture } from "./test/helpers";
import type { Agent, Task } from "./api/types";

describe("summarize", () => {
  it("zählt offline Agenten nicht als aktiv", () => {
    const agents = [agentFixture(), agentFixture({ id: "a2", status: "busy" })] as unknown as Agent[];
    const tasks = [
      taskFixture({ status: "in_progress" }),
      taskFixture({ id: "t2", status: "blocked" }),
      taskFixture({ id: "t3", status: "new" }),
    ] as unknown as Task[];
    expect(summarize(agents, tasks)).toEqual({ active: 1, running: 1, waiting: 1, problems: 1, agentErrors: 0 });
  });
});
