import { useEffect, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { CheckMenuItem, MenuItem, Submenu, type MenuOptions } from "@tauri-apps/api/menu";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { savedLayouts, type LayoutCommands } from "./layoutCommands";
import { presets, titles, type PanelId } from "./presets";

export interface ViewMenu {
  update(commands?: LayoutCommands, names?: string[]): void;
}

export async function installViewMenu(failed: (error: unknown) => void): Promise<ViewMenu> {
  // The app menu outlives individual live and playback workspaces.
  let active: LayoutCommands | undefined;
  const checks = await Promise.all(presets.map((name, index) => CheckMenuItem.new({
    text: name, accelerator: "Cmd+" + (index + 1), enabled: false, checked: false,
    action() {
      // macOS toggles a check item before it calls the handler, even on re-selection.
      if (!active?.select(name) || active.current === name) {
        void checks[index].setChecked(active?.current === name).catch(failed);
      }
    },
  })));

  const panels: MenuOptions["items"] = [];
  for (const id of Object.keys(titles) as PanelId[]) {
    if (["dogStatus", "dogControl", "repl", "logs"].includes(id)) panels.push({ item: "Separator" });
    panels.push({ text: titles[id], action: () => active?.addPanel(id) });
  }
  const add = await Submenu.new({ text: "Add Panel", enabled: false, items: panels });
  const listed = new Set(savedLayouts());
  const layoutItem = (name: string) => ({
    text: name.replaceAll("&", "&&"), action: () => active?.load(name),
  });
  const saved = await Submenu.new({ text: "Saved Layouts", enabled: false, items: [...listed].map(layoutItem) });
  const commands = await Promise.all([
    MenuItem.new({ text: "Save Layout…", enabled: false, action() {
      if (!active) return;
      void getCurrentWindow().setFocus().catch(console.error);
      active.showSave();
    } }),
    MenuItem.new({ text: "Import Layout…", enabled: false, action: () => active?.importLayout() }),
    MenuItem.new({ text: "Export Layout…", enabled: false, action: () => active?.exportLayout() }),
    MenuItem.new({ text: "Reset Current Preset", enabled: false, action: () => active?.reset() }),
  ]);
  const view = await Submenu.new({
    text: "View",
    items: [...checks, { item: "Separator" }, add, saved, ...commands, { item: "Separator" }, { item: "Fullscreen" }],
  });
  await invoke("install_view_menu", { rid: view.rid });

  return {
    update(next, names = []) {
      if (!!active !== !!next) {
        for (const item of [...checks, add, ...commands]) void item.setEnabled(!!next).catch(failed);
      }
      active = next;
      checks.forEach((item, index) => {
        void item.setChecked(presets[index] === next?.current).catch(failed);
      });
      names.forEach((name, index) => {
        if (listed.has(name)) return;
        listed.add(name);
        void saved.insert(layoutItem(name), index).catch(failed);
      });
      void saved.setEnabled(!!next && names.length > 0).catch(failed);
    },
  };
}

export function useViewMenu() {
  const [menu, setMenu] = useState<ViewMenu>();
  useEffect(() => {
    if (!isTauri() || !navigator.platform.startsWith("Mac")) return;
    function fallback(error: unknown) {
      console.error(error);
      setMenu(undefined);
    }
    void installViewMenu(fallback).then(setMenu).catch(fallback);
  }, []);
  return menu;
}
