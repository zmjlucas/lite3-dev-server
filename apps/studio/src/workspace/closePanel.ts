import type { DockviewApi, DockviewGroupPanel } from "dockview";

export function createClosePanelHandler(api: DockviewApi) {
  // Dockview shares one active group across the main window and all popouts.
  const lastActive = new WeakMap<Window, DockviewGroupPanel>();
  api.onDidActiveGroupChange(group => {
    if (group) lastActive.set(group.api.getWindow(), group);
  });

  return (view: Window | undefined) => {
    // Only an empty workspace can fall back to closing the main window.
    const open = api.groups.filter(group => group.activePanel);
    if (!open.length) return false;
    if (!view || view.document.querySelector("dialog[open]")) return true;
    const groups = open.filter(group => group.api.getWindow() === view);
    const focused = view.document.activeElement;
    // Arrow keys can focus a tab before the user selects it.
    const group = groups.find(item => item.element.contains(focused)) ??
      groups.find(item => item === lastActive.get(view)) ?? groups[0];
    if (!group) return true;
    const panel = (focused && group.model.getPanelForTab(focused)) ?? group.activePanel;
    panel?.api.close();

    const next = group.activePanel ? group : groups.find(item => item.activePanel) ??
      api.activeGroup ?? open.find(item => item.activePanel);
    if (next?.activePanel) {
      next.api.setActive();
      next.model.focusActiveTab();
    }
    return true;
  };
}
