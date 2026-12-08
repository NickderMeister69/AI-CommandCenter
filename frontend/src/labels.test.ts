import { describe, expect, it } from "vitest";
import { joinCommand, splitCommand } from "./labels";

describe("splitCommand", () => {
  it("trennt an Leerzeichen und respektiert Anführungszeichen", () => {
    expect(splitCommand('uv run pytest -k "nicht langsam"')).toEqual(["uv", "run", "pytest", "-k", "nicht langsam"]);
  });
  it("lässt Windows-Pfade mit Backslashes unverändert", () => {
    expect(splitCommand('"C:\\Program Files\\nodejs\\npm.cmd" test')).toEqual(["C:\\Program Files\\nodejs\\npm.cmd", "test"]);
  });
  it("behält leere Argumente in Anführungszeichen", () => {
    expect(splitCommand('prog "" x')).toEqual(["prog", "", "x"]);
  });
  it("meldet offene Anführungszeichen", () => {
    expect(() => splitCommand('prog "offen')).toThrow("Anführungszeichen");
  });
  it("ist mit joinCommand umkehrbar", () => {
    const cases = [
      ["python", "-c", "print('hallo welt')", "C:\\x y\\z"],
      ["echo", 'sagt "hi"', ""],
      ["npm", "test"],
    ];
    for (const argv of cases) expect(splitCommand(joinCommand(argv))).toEqual(argv);
  });
});
