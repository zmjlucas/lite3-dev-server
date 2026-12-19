import { Orientation, type Box, type SerializedDockview } from "dockview";
import { cameras, panelInfo, presets, type Preset } from "./presets";

export type CameraView = { source: string; zoom: number };

export interface WorkspaceLayout {
  schema: 1;
  preset: Preset;
  main: Box;
  dock: SerializedDockview;
  views?: Record<string, CameraView>;
}

type Grid = SerializedDockview["grid"];
type Node = Grid["root"];
type Group = Exclude<Node["data"], Node[]>;

function check(valid: unknown): asserts valid {
  if (!valid) throw new Error("Invalid Studio layout");
}

function bounds({ left, top, width, height }: Box): Box {
  check([left, top, width, height].every(Number.isFinite) && width > 0 && height > 0);
  return { left, top, width, height };
}

// Rebuild the panel registry from the visual tree. Never deserialize component
// parameters, window URLs, commands or session settings from a layout file.
export function readLayout(text: string): WorkspaceLayout {
  const { schema, preset, main, dock, views }: WorkspaceLayout = JSON.parse(text);
  check(schema === 1 && presets.includes(preset));
  const panels: SerializedDockview["panels"] = {};
  const groups = new Set<string>();

  function group({ id, views, activeView }: Group): Group {
    check(typeof id === "string" && !groups.has(id) && Array.isArray(views));
    groups.add(id);
    for (const view of views) {
      check(!Object.hasOwn(panels, view));
      const { component, title } = panelInfo(view);
      panels[view] = { id: view, contentComponent: component, title };
    }
    return { id, views, activeView: activeView && views.includes(activeView) ? activeView : views[0] };
  }

  function node({ type, size, data, visible }: Node): Node {
    check(size === undefined || (Number.isFinite(size) && size >= 0));
    check(Array.isArray(data) ? type === "branch" : type === "leaf");
    return {
      type, size, data: Array.isArray(data) ? data.map(node) : group(data),
      visible: visible === false ? false : undefined,
    };
  }

  function grid({ root, width, height, orientation }: Grid): Grid {
    check(root.type === "branch" && [width, height].every(Number.isFinite));
    check(Object.values(Orientation).includes(orientation));
    return { root: node(root), width, height, orientation };
  }

  const layout: SerializedDockview = { grid: grid(dock.grid), panels };
  if (dock.floatingGroups?.length) {
    layout.floatingGroups = dock.floatingGroups.map(({ data, grid: childGrid, position }) => {
      check(data || childGrid);
      check(position && Number.isFinite(position.width) && position.width > 0 && Number.isFinite(position.height) && position.height > 0);
      return {
        data: data ? group(data) : undefined,
        grid: childGrid ? grid(childGrid) : undefined,
        position,
      };
    });
  }
  layout.popoutGroups = dock.popoutGroups?.map(({ position, data, grid: childGrid, gridReferenceGroup }) => {
    check(data || childGrid);
    return {
      data: data ? group(data) : undefined,
      grid: childGrid ? grid(childGrid) : undefined,
      position: position && bounds(position),
      gridReferenceGroup: gridReferenceGroup && groups.has(gridReferenceGroup) ? gridReferenceGroup : undefined,
    };
  });
  if (dock.activeGroup && groups.has(dock.activeGroup)) layout.activeGroup = dock.activeGroup;
  const saved: Record<string, CameraView> = {};
  for (const [id, value] of Object.entries(views ?? {})) {
    if (!Object.hasOwn(panels, id) || !cameras.includes(panelInfo(id).component)) continue;
    check(typeof value.source === "string" && Number.isFinite(value.zoom) && value.zoom >= 1 && value.zoom <= 8);
    saved[id] = { source: value.source, zoom: value.zoom };
  }
  return { schema: 1, preset, main: bounds(main), dock: layout, views: saved };
}

export function fitWindow(box: Box, displays: Box[]): Box {
  const current = displays.find(area =>
    box.left >= area.left && box.top >= area.top &&
    box.left + Math.min(220, box.width) <= area.left + area.width &&
    box.top + Math.min(80, box.height) <= area.top + area.height
  );
  if (current || !displays.length) return box;
  const monitor = displays[0];
  const width = Math.min(box.width, monitor.width);
  const height = Math.min(box.height, monitor.height);
  return {
    width, height,
    left: monitor.left + Math.round((monitor.width - width) / 2),
    top: monitor.top + Math.round((monitor.height - height) / 2),
  };
}

export function adaptLayout(layout: WorkspaceLayout, displays: Box[]): WorkspaceLayout {
  const copy = structuredClone(layout);
  copy.main = fitWindow(copy.main, displays);
  for (const group of copy.dock.popoutGroups ?? []) {
    if (group.position) group.position = fitWindow(group.position, displays);
  }
  return copy;
}
