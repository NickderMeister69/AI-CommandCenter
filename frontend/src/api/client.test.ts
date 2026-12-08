import { describe, expect, it, vi } from "vitest";
import { api, ApiError } from "./client";
import { mockFetch } from "../test/helpers";

describe("api client", () => {
  it("übernimmt Begründungen des Qualitätsgates", async () => {
    mockFetch({
      "POST /api/tasks/t1/transition": () => ({
        status: 409,
        body: { detail: "Qualitätsgate nicht bestanden.", reasons: ["Prüfung „pytest“ ist nicht bestanden"] },
      }),
    });
    const err = await api.transition("t1", "succeeded", 3).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(409);
    expect((err as ApiError).reasons).toEqual(["Prüfung „pytest“ ist nicht bestanden"]);
  });

  it("macht FastAPI-Validierungsfehler lesbar", async () => {
    mockFetch({
      "POST /api/tasks": () => ({ status: 422, body: { detail: [{ loc: ["body", "title"], msg: "Field required" }] } }),
    });
    await expect(api.createTask({ title: "", category: "other" })).rejects.toThrow("title: Field required");
  });

  it("meldet ein nicht erreichbares Backend verständlich", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    await expect(api.health()).rejects.toThrow("Backend nicht erreichbar");
  });

  it("sendet expected_version beim Statuswechsel", async () => {
    const f = mockFetch({ "POST /api/tasks/t1/transition": { id: "t1" } });
    await api.transition("t1", "in_progress", 7);
    const init = f.mock.calls[0]?.[1];
    expect(JSON.parse(String(init?.body))).toEqual({ to: "in_progress", reason: null, expected_version: 7 });
    expect((init?.headers as Record<string, string>)["X-AICC-Client"]).toBe("web");
  });
});
