import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { agentFixture, FakeWebSocket, mockFetch, renderAt, taskFixture } from "../test/helpers";
import { Agents } from "./Agents";
import { TaskDetail } from "./TaskDetail";
import { Usage } from "./Usage";

describe("Agent Manager", () => {
  it("zeigt ehrlich, dass kein Adapter implementiert ist", async () => {
    mockFetch({ "/api/agents": [agentFixture()], "/api/adapters": [] });
    renderAt("/agents", "/agents", <Agents />);
    expect(await screen.findByText("Claude Code")).toBeInTheDocument();
    expect(screen.getByText("nicht implementiert")).toBeInTheDocument();
    expect(screen.getByText("Offline")).toBeInTheDocument();
  });

  it("gibt Auswahlfeldern einen sauberen zugänglichen Namen", async () => {
    mockFetch({ "/api/agents": [], "/api/adapters": [] });
    renderAt("/agents", "/agents", <Agents />);
    // Name ohne angehängten Auswahlwert – sonst finden Screenreader das Feld nicht verständlich.
    expect(await screen.findByRole("combobox", { name: "Adapter" })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Art" })).toBeInTheDocument();
  });
});

describe("Lokales Modell als Agent", () => {
  const catalog = [
    { type_name: "ollama", display_name: "Ollama (lokales Modell)", implemented: true, interface: "HTTP", note: "",
      capabilities: { supports_working_directory: false }, config_help: "", required_permission: null },
  ];

  it("legt einen Ollama-Agenten mit Modellauswahl und ohne Berechtigungen an", async () => {
    const f = mockFetch({
      "/api/agents": [],
      "/api/adapters": catalog,
      "/api/adapters/ollama/models": [
        { name: "qwen2.5:7b", size_bytes: 4_700_000_000, family: "qwen2", parameter_size: "7.6B", quantization: "Q4_K_M" },
      ],
      "POST /api/agents": agentFixture({ id: "a2", adapter_type: "ollama" }),
    });
    renderAt("/agents", "/agents", <Agents />);
    const model = await screen.findByRole("combobox", { name: "Lokales Modell" });
    await waitFor(() => expect(model).toBeEnabled());
    expect(screen.queryByText("Berechtigungen (nur was nötig ist)")).not.toBeInTheDocument();
    await userEvent.type(screen.getByRole("textbox", { name: "Name" }), "Lokal Qwen");
    await userEvent.selectOptions(model, "qwen2.5:7b");
    await userEvent.type(screen.getByRole("textbox", { name: /Systemanweisung/ }), "Fasse Logs zusammen.");
    await userEvent.click(screen.getByRole("button", { name: "Agent registrieren" }));
    await waitFor(() => expect(f.mock.calls.some((c) => c[1]?.method === "POST")).toBe(true));
    const call = f.mock.calls.find((c) => c[1]?.method === "POST");
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({
      name: "Lokal Qwen",
      provider: "Ollama",
      model: "qwen2.5:7b",
      adapter_type: "ollama",
      kind: "local",
      permissions: [],
      config: { model: "qwen2.5:7b", system_prompt: "Fasse Logs zusammen." },
    });
  });

  it("sagt ehrlich, wenn Ollama nicht erreichbar ist", async () => {
    mockFetch({
      "/api/agents": [],
      "/api/adapters": catalog,
      "/api/adapters/ollama/models": () => ({ status: 503, body: { detail: "Ollama nicht erreichbar", reasons: [] } }),
    });
    renderAt("/agents", "/agents", <Agents />);
    expect(await screen.findByText(/Ollama ist nicht erreichbar/)).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Lokales Modell" })).toBeDisabled();
  });
});

describe("Claude Code als Agent", () => {
  it("legt einen Claude-Code-Agenten mit Konto, Grenzen und Berechtigungen an", async () => {
    const f = mockFetch({
      "/api/agents": [],
      "/api/adapters": [
        { type_name: "claude_code", display_name: "Claude Code", implemented: true, interface: "CLI", note: "",
          capabilities: { supports_working_directory: true }, config_help: "", required_permission: null },
      ],
      "/api/adapters/ollama/models": [],
      "/api/claude/accounts": {
        profiles: [{ id: 1, label: "privat", config_dir: null, effective_dir: "C:\\Users\\n\\.claude", capture: "full",
          is_default: true, auth: { state: "logged_in", email: "p@example.invalid" } }],
        default_profile_id: 1, default_config_dir: null, claude_available: true, can_switch: true,
      },
      "POST /api/agents": agentFixture({ id: "a3" }),
    });
    renderAt("/agents", "/agents", <Agents />);
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Adapter" }), "claude_code");
    const konto = screen.getByRole("combobox", { name: "Konto" });
    await screen.findByRole("option", { name: "privat – p@example.invalid" });
    await userEvent.selectOptions(konto, "C:\\Users\\n\\.claude");
    await userEvent.type(screen.getByRole("textbox", { name: "Name" }), "CC Prüfer");
    await userEvent.type(screen.getByRole("textbox", { name: "Modell (optional)" }), "sonnet");
    await userEvent.click(screen.getByRole("button", { name: "Agent registrieren" }));
    await waitFor(() => expect(f.mock.calls.some((c) => c[1]?.method === "POST")).toBe(true));
    const body = JSON.parse(String(f.mock.calls.find((c) => c[1]?.method === "POST")?.[1]?.body));
    expect(body).toEqual({
      name: "CC Prüfer",
      provider: "Anthropic",
      model: "sonnet",
      adapter_type: "claude_code",
      kind: "external",
      permissions: ["fs.read"],
      config: { permission_mode: "dontAsk", model: "sonnet", config_dir: "C:\\Users\\n\\.claude", max_turns: 30 },
    });
  });
});

describe("Aufgabendetail", () => {
  const routes = () => ({
    "/api/tasks/t1": taskFixture({
      checks: [{ id: 1, task_id: "t1", name: "pytest", kind: "test", required: true, status: "pending", details: null,
        reported_by_kind: null, reported_by_id: null, created_at: "", completed_at: null }],
    }),
    "/api/agents": [agentFixture()],
    "/api/events?task_id=t1&limit=200": [],
    "/api/tasks/t1/messages": [],
    "/api/tasks/t1/gate": { passed: false, reasons: ["Verpflichtende Prüfung „pytest“ ist nicht bestanden (Status: pending)."] },
    "/api/tasks/t1/runs": [],
    "/api/projects": [],
  });

  it("zeigt Gate-Gründe und unbekannten Fortschritt", async () => {
    mockFetch(routes());
    renderAt("/tasks/t1", "/tasks/:id", <TaskDetail />);
    expect(await screen.findByText("Qualitätsgate nicht bestanden")).toBeInTheDocument();
    expect(screen.getByText(/pytest“ ist nicht bestanden/)).toBeInTheDocument();
    expect(screen.getByText(/unbekannt \(kein Agent meldet Fortschritt\)/)).toBeInTheDocument();
  });

  it("verlangt eine Begründung für „fehlgeschlagen“", async () => {
    mockFetch(routes());
    renderAt("/tasks/t1", "/tasks/:id", <TaskDetail />);
    const failed = await screen.findByRole("button", { name: "→ Fehlgeschlagen" });
    expect(failed).toBeDisabled();
    await userEvent.type(screen.getByPlaceholderText(/Begründung/), "Agent lieferte nichts");
    expect(failed).toBeEnabled();
  });

  it("zeigt Ablehnung des Backends mit Gründen an", async () => {
    mockFetch({
      ...routes(),
      "POST /api/tasks/t1/transition": () => ({
        status: 409,
        body: { detail: "Qualitätsgate nicht bestanden.", reasons: ["Grund A"] },
      }),
    });
    renderAt("/tasks/t1", "/tasks/:id", <TaskDetail />);
    await userEvent.click(await screen.findByRole("button", { name: "→ Erfolgreich abgeschlossen" }));
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("Grund A")).toBeInTheDocument();
  });

  it("lädt nach einem Live-Ereignis neu", async () => {
    const f = mockFetch(routes());
    renderAt("/tasks/t1", "/tasks/:id", <TaskDetail />);
    await screen.findByText("Logs analysieren");
    const before = f.mock.calls.filter((c) => String(c[0]) === "/api/tasks/t1").length;
    FakeWebSocket.instances[0]?.emit({ id: 9, created_at: "", type: "task.updated", actor_kind: "user",
      actor_id: null, task_id: "t1", agent_id: null, data: {} });
    await waitFor(() =>
      expect(f.mock.calls.filter((c) => String(c[0]) === "/api/tasks/t1").length).toBeGreaterThan(before),
    );
  });
});

describe("Usage & Economy", () => {
  it("kennzeichnet Herkunft und fehlende Werte", async () => {
    mockFetch({
      "/api/agents": [agentFixture()],
      "/api/usage/summary": [{
        agent_id: "a1", records: 2,
        input_tokens: { value: 1500, quality: "provider_reported", missing_records: 0 },
        output_tokens: { value: 300, quality: "provider_reported", missing_records: 0 },
        cost: { value: null, quality: "unavailable", missing_records: 2 }, currency: null,
        duration_ms: { value: 4000, quality: "measured", missing_records: 1 },
      }],
    });
    renderAt("/usage", "/usage", <Usage />);
    await screen.findByRole("cell", { name: "Claude Code" });
    // 2 Tabellenzellen der Agenten-Tabelle + 1 Legendeneintrag
    expect(screen.getAllByText(/vom Anbieter gemeldet/, { selector: "td span" })).toHaveLength(2);
    expect(screen.getByText("vom Anbieter gemeldet", { selector: "li" })).toBeInTheDocument();
    expect(screen.getByText("nicht verfügbar", { selector: "td span" })).toBeInTheDocument();
    expect(screen.getByText(/exakt gemessen, 1 ohne Wert/)).toBeInTheDocument();
  });
});
