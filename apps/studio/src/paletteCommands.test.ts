import { describe, expect, it, vi } from "vitest";
import { buildCommands, filterCommands, shouldIgnoreGlobalShortcut } from "./paletteCommands";

describe("paletteCommands", () => {
  const baseCtx = () => ({
    home: false,
    theme: "light" as const,
    preset: "Monitor" as const,
    openPanels: new Set<"wide">(["wide"]),
    savedLayouts: ["Lab Dual"],
    openPanel: vi.fn(),
    selectPreset: vi.fn(),
    loadLayout: vi.fn(),
    saveLayout: vi.fn(),
    importLayout: vi.fn(),
    exportLayout: vi.fn(),
    resetPreset: vi.fn(),
    toggleTheme: vi.fn(),
    openSettings: vi.fn(),
    replayTutorial: vi.fn(),
  });

  it("never indexes robot motion, lease control, reset stop, or E-STOP actions", () => {
    const cmds = buildCommands(baseCtx());
    const forbidden = /\b(e-?stop|take control|release|stand up|lie down|jog|move_to|execute|reset stop)\b/i;
    for (const cmd of cmds) {
      expect(cmd.label).not.toMatch(forbidden);
      expect(cmd.id).not.toMatch(/^(motion|estop|lease|control\.acquire)/i);
    }
    expect(filterCommands(cmds, "estop")).toEqual([]);
    expect(filterCommands(cmds, "take control")).toEqual([]);
  });

  it("restricts Home mode commands to offline-safe tools and app settings", () => {
    const cmds = buildCommands({ ...baseCtx(), home: true });
    expect(cmds.some(c => c.group === "Presets")).toBe(false);
    expect(cmds.some(c => c.group === "Layouts")).toBe(false);
    const panelIds = cmds.filter(c => c.group === "Panels").map(c => c.id);
    expect(panelIds).toEqual([
      "panel:connection", "panel:sequence", "panel:deployment", "panel:diagnostics", "panel:logs",
    ]);
  });

  it("marks currently open panels and supports multi-token case-insensitive search", () => {
    const cmds = buildCommands(baseCtx());
    expect(cmds.find(c => c.id === "panel:wide")?.badge).toBe("Open");
    expect(cmds.find(c => c.id === "panel:logs")?.badge).toBeUndefined();
    const hits = filterCommands(cmds, "dark theme");
    expect(hits.map(c => c.id)).toContain("theme:toggle");
  });

  it("ignores global shortcuts when focus is inside inputs, textareas, contenteditable, or .drive-pad", () => {
    const makeEl = (tag: string, closestMatch = false, editable = false) => ({
      tagName: tag,
      isContentEditable: editable,
      closest: (sel: string) => (closestMatch && sel.includes(".drive-pad") ? {} : null),
    }) as unknown as EventTarget;
    expect(shouldIgnoreGlobalShortcut(makeEl("INPUT"))).toBe(true);
    expect(shouldIgnoreGlobalShortcut(makeEl("TEXTAREA"))).toBe(true);
    expect(shouldIgnoreGlobalShortcut(makeEl("DIV", false, true))).toBe(true);
    expect(shouldIgnoreGlobalShortcut(makeEl("FIELDSET", true))).toBe(true);
    expect(shouldIgnoreGlobalShortcut(makeEl("BUTTON", false))).toBe(false);
    expect(shouldIgnoreGlobalShortcut(null)).toBe(false);
  });
});
