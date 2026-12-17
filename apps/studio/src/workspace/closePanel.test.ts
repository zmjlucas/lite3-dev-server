import { expect, it, vi } from "vitest";
import type { DockviewApi, DockviewGroupPanel } from "dockview";
import { createClosePanelHandler } from "./closePanel";

function workspace() {
  const view = () => ({ document: { activeElement: null, querySelector: () => null } }) as unknown as Window;
  const main = view();
  const child = view();
  const groups: DockviewGroupPanel[] = [];
  let activate: (group: DockviewGroupPanel) => void;
  const close = createClosePanelHandler({
    groups,
    onDidActiveGroupChange(listener: typeof activate) { activate = listener; },
  } as DockviewApi);

  function add(view: Window) {
    const panel = { api: { close: vi.fn(() => {
      groups.splice(groups.indexOf(group), 1);
      Object.assign(group, { activePanel: undefined });
    }) } };
    const group = {
      activePanel: panel,
      element: { contains: (target: Element | null) => !!target },
      api: { getWindow: () => view, setActive: vi.fn(() => activate(group)) },
      model: { focusActiveTab: vi.fn() },
    } as unknown as DockviewGroupPanel;
    groups.push(group);
    group.api.setActive();
    return group;
  }
  return { add, close, main, child };
}

it("closes the focused tab and focuses the remaining selection in the same group", () => {
  const { main, add, close } = workspace();
  const group = add(main);
  const tab = { api: { close: vi.fn() } };
  Object.assign(main.document, { activeElement: {} });
  Object.assign(group.model, { getPanelForTab: () => tab });
  expect(close(main)).toBe(true);
  expect(tab.api.close).toHaveBeenCalledOnce();
  expect(group.activePanel!.api.close).not.toHaveBeenCalled();
  expect(group.model.focusActiveTab).toHaveBeenCalledOnce();
});

it("remembers the last active group per window and keeps focus in that window", () => {
  const { main, child, add, close } = workspace();
  const first = add(child);
  const second = add(child);
  const panel = second.activePanel!;
  const docked = add(main);
  expect(close(child)).toBe(true);
  expect(panel.api.close).toHaveBeenCalledOnce();
  expect(first.model.focusActiveTab).toHaveBeenCalledOnce();
  expect(docked.activePanel!.api.close).not.toHaveBeenCalled();
  expect(close(child)).toBe(true);
  expect(docked.model.focusActiveTab).toHaveBeenCalledOnce();
});

it("allows the window close fallback only after the last tab closes", () => {
  const { main, child, add, close } = workspace();
  const detached = add(child);
  expect(close(main)).toBe(true);
  expect(detached.activePanel!.api.close).not.toHaveBeenCalled();
  expect(close(child)).toBe(true);
  expect(close(main)).toBe(false);
});

it("keeps the panel open behind a confirmation dialog", () => {
  const { main, add, close } = workspace();
  const group = add(main);
  Object.assign(main.document, { querySelector: () => ({}) });
  expect(close(main)).toBe(true);
  expect(group.activePanel!.api.close).not.toHaveBeenCalled();
});
