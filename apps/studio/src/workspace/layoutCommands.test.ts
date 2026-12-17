import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { mockIPC } from "@tauri-apps/api/mocks";
import { readLayout } from "./layouts";
import { layoutCommands, savedLayouts } from "./layoutCommands";
import { installViewMenu } from "./viewMenu";

const layout = readLayout(JSON.stringify({
  schema: 1, preset: "Monitor", main: { left: 0, top: 0, width: 1200, height: 800 },
  dock: { grid: { width: 1200, height: 720, orientation: "HORIZONTAL",
    root: { type: "branch", data: [{ type: "leaf", data: { id: "1", views: ["wide"] } }] } } },
}));

function workspace() {
  return {
    saveLayout: vi.fn(() => layout), restoreLayout: vi.fn(), preset: vi.fn(),
    openPanel: vi.fn(), detach: vi.fn(), dock: vi.fn(), handleClosePanel: vi.fn(),
  };
}

beforeEach(() => {
  vi.stubGlobal("window", { crypto });
  const entries: Record<string, string> = { "lite3.workspace": "unrelated" };
  vi.stubGlobal("localStorage", Object.assign(entries, {
    getItem: (key: string) => entries[key] ?? null,
    setItem: (key: string, text: string) => { entries[key] = text; },
  }));
});
afterEach(() => vi.unstubAllGlobals());

it("keeps the original layout until the operator confirms replacement", () => {
  const controller = workspace();
  const actions = layoutCommands(controller, "Monitor", vi.fn(), vi.fn());
  actions.save(" Lab ", false);
  controller.saveLayout.mockReturnValue({ ...layout, preset: "Teach" });
  expect(actions.save("Lab", false)).toBe("confirm");
  actions.load("Lab");
  expect(controller.restoreLayout).toHaveBeenLastCalledWith(layout);
  actions.save("lab", false);
  actions.save("Lab", true);
  actions.save("Desk", false);
  expect(savedLayouts()).toEqual(["Desk", "Lab", "lab"]);
  actions.load("Lab");
  expect(controller.restoreLayout).toHaveBeenLastCalledWith({ ...layout, preset: "Teach" });
});

it("exchanges layout files through the selected path and validates them before restore", async () => {
  const controller = workspace();
  const report = vi.fn();
  const actions = layoutCommands(controller, "Monitor", vi.fn(), report);
  let file = "";
  let path: string | null = "desk.json";
  mockIPC((cmd, args) => {
    if (cmd === "plugin:dialog|save" || cmd === "plugin:dialog|open") return path;
    const data = args as { path: string; layout: string };
    if (data.path !== "desk.json") throw new Error("Unexpected path");
    if (cmd === "export_layout") {
      file = data.layout;
      return;
    }
    if (cmd === "import_layout") return file;
    throw new Error(cmd);
  });
  await actions.exportLayout();
  await actions.importLayout();
  expect(controller.restoreLayout).toHaveBeenCalledWith(layout);
  expect(report).not.toHaveBeenCalled();
  file = '{"schema":2}';
  await actions.importLayout();
  expect(report).toHaveBeenCalledOnce();
  path = null;
  await actions.importLayout();
  await actions.exportLayout();
  expect(controller.restoreLayout).toHaveBeenCalledOnce();
  expect(controller.saveLayout).toHaveBeenCalledOnce();
});

it("routes native menu actions only to the active workspace and restores a toggled checkmark", async () => {
  const handlers = new Map<string, () => void>();
  const requests = vi.fn((cmd: string, args?: unknown) => {
    if (cmd === "plugin:menu|new") {
      const { options, handler } = args as { options: { text: string }; handler: { onmessage(): void } };
      handlers.set(options.text, () => handler.onmessage());
      return [handlers.size + 2, options.text];
    }
  });
  mockIPC(requests);
  const menu = await installViewMenu(vi.fn());
  const live = workspace();
  const playback = workspace();
  menu.update(layoutCommands(live, "Monitor", vi.fn(), vi.fn()));
  handlers.get("Control")!();
  expect(live.preset).toHaveBeenCalledWith("Control");
  menu.update();
  handlers.get("Control")!();
  expect(live.preset).toHaveBeenCalledOnce();
  menu.update(layoutCommands(playback, "Review", vi.fn(), vi.fn()));
  requests.mockClear();
  handlers.get("Review")!();
  expect(requests).toHaveBeenCalledWith("plugin:menu|set_checked", expect.objectContaining({ checked: true }));
  handlers.get("Reset Current Preset")!();
  expect(playback.preset).toHaveBeenLastCalledWith("Review", true);
  expect(live.preset).toHaveBeenCalledOnce();
});
