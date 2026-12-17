import { invoke } from "@tauri-apps/api/core";
import { open, save } from "@tauri-apps/plugin-dialog";
import { readLayout } from "./layouts";
import type { PanelId, Preset } from "./presets";
import type { WorkspaceHandle } from "./Workspace";

const prefix = "lite3.layout.";
const filters = [{ name: "Studio layout", extensions: ["json"] }];

export function savedLayouts() {
  return Object.keys(localStorage).filter(key => key.startsWith(prefix)).map(key => key.slice(prefix.length)).sort();
}

export function layoutCommands(
  controller: WorkspaceHandle, current: Preset, showSave: () => void, report: (message: string) => void,
) {
  const failed = (error: unknown) => report(String(error));
  return {
    current,
    select(name: Preset) {
      try {
        controller.preset(name);
        return true;
      } catch (error) {
        failed(error);
        return false;
      }
    },
    addPanel: (id: PanelId) => controller.openPanel(id, true),
    load(name: string) {
      try { controller.restoreLayout(readLayout(localStorage.getItem(prefix + name)!)); }
      catch (error) { failed(error); }
    },
    showSave,
    save(name: string, replace: boolean) {
      name = name.trim();
      if (!name) return "empty";
      const key = prefix + name;
      if (!replace && localStorage.getItem(key) !== null) return "confirm";
      localStorage.setItem(key, JSON.stringify(controller.saveLayout()));
      return "saved";
    },
    async importLayout() {
      try {
        const path = await open({ filters });
        if (path) controller.restoreLayout(readLayout(await invoke<string>("import_layout", { path })));
      } catch (error) { failed(error); }
    },
    async exportLayout() {
      try {
        const path = await save({ filters, defaultPath: current + ".json" });
        if (path) await invoke("export_layout", { path, layout: JSON.stringify(controller.saveLayout(), null, 2) });
      } catch (error) { failed(error); }
    },
    reset: () => controller.preset(current, true),
  };
}

export type LayoutCommands = ReturnType<typeof layoutCommands>;
