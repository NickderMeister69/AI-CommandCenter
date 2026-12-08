import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { mockFetch, renderAt } from "../test/helpers";
import { AccountSwitcher } from "./AccountSwitcher";

// Testdaten im Format der Backend-API (keine echten Konten).
const profile = (id: number, label: string, email: string, isDefault: boolean, state = "logged_in") => ({
  id, label, config_dir: null, effective_dir: "x", capture: "metadata", is_default: isDefault,
  auth: { state, auth_method: "claude.ai", email, organization: null, login_expires_at: null, config_directory: null, detail: null },
  integration: { hooks: true, telemetry: true, account_matches: true, problem: null },
  activity: { active_sessions: 0, open_sessions: 0, last_seen_email: null, last_activity_at: null, total_tokens: 0, cost_usd_micros: 0 },
});
const accounts = (defaultId: number, canSwitch = true) => ({
  profiles: [
    profile(1, "privat", "privat@example.invalid", defaultId === 1),
    profile(2, "petaFuel", "firma@example.invalid", defaultId === 2, "logged_out"),
  ],
  default_profile_id: defaultId, default_config_dir: null, claude_available: true, can_switch: canSwitch,
});

describe("Kontowahlschalter", () => {
  it("zeigt das Standardkonto mit E-Mail und wechselt mit einem Klick", async () => {
    let current = 1;
    const fetchMock = mockFetch({
      "/api/claude/accounts": () => ({ status: 200, body: accounts(current) }),
      "POST /api/claude/profiles/2/activate": () => {
        current = 2;
        return { status: 200, body: accounts(2) };
      },
    });
    renderAt("/", "/", <AccountSwitcher />);
    const privat = await screen.findByRole("radio", { name: /privat/ });
    expect(privat).toHaveAttribute("aria-checked", "true");
    expect(privat).toHaveTextContent("privat@example.invalid");
    const firma = screen.getByRole("radio", { name: /petaFuel/ });
    expect(firma).toHaveTextContent("nicht angemeldet");
    await userEvent.click(firma);
    expect(fetchMock).toHaveBeenCalledWith("/api/claude/profiles/2/activate", expect.objectContaining({ method: "POST" }));
    expect(await screen.findByRole("radio", { name: /petaFuel/, checked: true })).toBeInTheDocument();
  });

  it("sperrt den Wechsel, wenn das System ihn nicht unterstützt", async () => {
    mockFetch({ "/api/claude/accounts": accounts(1, false) });
    renderAt("/", "/", <AccountSwitcher />);
    expect(await screen.findByRole("radio", { name: /petaFuel/ })).toBeDisabled();
  });

  it("verweist auf die Einrichtung, wenn noch kein Konto angelegt ist", async () => {
    mockFetch({
      "/api/claude/accounts": { profiles: [], default_profile_id: null, default_config_dir: null, claude_available: true, can_switch: true },
    });
    renderAt("/", "/", <AccountSwitcher />);
    expect(await screen.findByRole("link", { name: "Claude-Code-Konto einrichten" })).toHaveAttribute("href", "/claude-code#konten");
  });

  it("zeigt Fehler beim Wechsel an", async () => {
    mockFetch({
      "/api/claude/accounts": accounts(1),
      "POST /api/claude/profiles/2/activate": () => ({ status: 501, body: { detail: "Nur unter Windows." } }),
    });
    renderAt("/", "/", <AccountSwitcher />);
    await userEvent.click(await screen.findByRole("radio", { name: /petaFuel/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Nur unter Windows.");
  });
});
