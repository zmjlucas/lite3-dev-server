import { isTauri } from "@tauri-apps/api/core";
import {
  availableMonitors, cursorPosition, getAllWindows, getCurrentWindow, PhysicalPosition, PhysicalSize,
  Window as NativeWindow,
} from "@tauri-apps/api/window";
import type { Box, DockviewApi, IDockviewPanel, SerializedDockview } from "dockview";
import { fitWindow } from "./layouts";

declare global {
  interface Window { studioWindowLabel?: string }
}

export async function workAreas(): Promise<Box[]> {
  if (!isTauri()) return [{ left: 0, top: 0, width: screen.availWidth, height: screen.availHeight }];
  return (await availableMonitors()).map(({ workArea: { position, size } }) => ({
    left: position.x, top: position.y, width: size.width, height: size.height,
  })).sort((a, b) => a.left - b.left || a.top - b.top);
}

function screenBox(view: Window): Box {
  return { left: view.screenX, top: view.screenY, width: view.innerWidth, height: view.innerHeight };
}

type NativeBinding = { handle: NativeWindow; bounds: Box; release: (() => void)[] };

// Layout files use native physical pixels. WebView coordinates alone can be
// stale on macOS, and two windows can have different scale factors.
export class StudioWindows {
  private bindings = new Map<Window, NativeBinding>();
  private restoring = new Map<string, Box>();
  displays: Box[] = [];

  constructor(private changed: () => void) {}

  bounds(view: Window) {
    return this.bindings.get(view)?.bounds ?? screenBox(view);
  }

  viewForLabel(label: string) {
    for (const [view, binding] of this.bindings) {
      if (binding.handle.label === label) return view;
    }
  }

  async bind(view: Window, panel?: string) {
    if (!isTauri()) return;
    // WebKit can inherit the opener's scripts for a window opened via window.open.
    // Bind each new native window once, even if its injected label is missing.
    const available = view === window ? [getCurrentWindow()] : (await getAllWindows())
      .filter(handle => handle.label.startsWith("panel-") &&
        ![...this.bindings.values()].some(binding => binding.handle.label === handle.label))
      .sort((a, b) => Number(a.label.slice(6)) - Number(b.label.slice(6)));
    const handle = available.find(item => item.label === view.studioWindowLabel) ?? available[0];
    if (!handle) throw new Error("Could not find the panel window");
    const bounds = screenBox(view);
    const binding: NativeBinding = { handle, bounds, release: [] };
    this.bindings.set(view, binding);
    const [position, size] = await Promise.all([handle.outerPosition(), handle.innerSize()]);
    Object.assign(bounds, { left: position.x, top: position.y, width: size.width, height: size.height });
    binding.release.push(await handle.onMoved(({ payload }) => {
      bounds.left = payload.x;
      bounds.top = payload.y;
      this.changed();
    }), await handle.onResized(({ payload }) => {
      bounds.width = payload.width;
      bounds.height = payload.height;
      this.changed();
    }));
    if (panel) {
      binding.release.push(await handle.onCloseRequested(event => {
        // Give Dockview the live DOM before the OS destroys its webview.
        event.preventDefault();
        view.dispatchEvent(new Event("beforeunload"));
      }));
      const target = this.restoring.get(panel);
      this.restoring.delete(panel);
      if (target) await this.place(view, target);
    }
    this.changed();
  }

  close(view: Window) {
    const binding = this.bindings.get(view);
    if (!binding) return;
    this.bindings.delete(view);
    for (const stop of binding.release) stop();
    if (view !== window) void binding.handle.destroy().catch(console.error);
  }

  async place(view: Window, box: Box) {
    const binding = this.bindings.get(view);
    if (!binding) return;
    const { left, top, width, height } = fitWindow(box, this.displays);
    await binding.handle.setPosition(new PhysicalPosition(left, top));
    await binding.handle.setSize(new PhysicalSize(width, height));
  }

  restore(dock: SerializedDockview) {
    this.restoring.clear();
    if (!isTauri()) return;
    for (const popup of dock.popoutGroups ?? []) {
      let group = popup.data;
      let node = popup.grid?.root;
      while (node && Array.isArray(node.data)) node = node.data[0];
      if (node && !Array.isArray(node.data)) group = node.data;
      if (group && popup.position) {
        this.restoring.set(group.views[0], popup.position);
        popup.position = null;
      }
    }
  }

  async detach(api: DockviewApi, panel: IDockviewPanel, drag?: DragEvent) {
    const parent = panel.group.element.ownerDocument.defaultView ?? window;
    const { width, height } = panel.group.element.getBoundingClientRect();
    const scale = isTauri() ? parent.devicePixelRatio : 1;
    let { left, top } = this.bounds(parent);
    left += Math.round(48 * scale);
    top += Math.round(48 * scale);
    if (drag) {
      const { x, y } = isTauri() ? await cursorPosition() : { x: drag.screenX, y: drag.screenY };
      const windows = [window, ...api.getPopouts().map(popup => popup.window)];
      if (windows.some(view => {
        const rect = this.bounds(view);
        return x >= rect.left && x <= rect.left + rect.width &&
          y >= rect.top && y <= rect.top + rect.height;
      })) return;
      left = x - Math.round(96 * scale);
      top = y - Math.round(24 * scale);
    }
    const box = fitWindow({
      left, top,
      width: Math.round(Math.max(560, width) * scale),
      height: Math.round(Math.max(380, height + 44) * scale),
    }, this.displays);
    this.restoring.set(panel.id, box);
    const opened = await api.addPopoutGroup(panel, isTauri() ? {} : { position: box });
    if (!opened) throw new Error("Cannot open a detached window");
  }
}
