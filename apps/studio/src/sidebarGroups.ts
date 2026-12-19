import type { PanelId } from "./workspace/presets";

export type SidebarGroup = {
  label: string;
  items: readonly PanelId[];
};

export const sidebarGroups: readonly SidebarGroup[] = [
  { label: "Cameras", items: ["wide"] },
  { label: "Control", items: ["dogControl", "armControl", "speaker", "repl"] },
  { label: "Authoring", items: ["sequence", "recording", "timeline"] },
  { label: "System", items: ["connection", "deployment", "diagnostics", "logs"] },
];

export function panelIndicator(
  id: PanelId,
  openPanels?: ReadonlySet<PanelId>,
  activePanel?: PanelId,
): "active" | "open" | "closed" {
  if (activePanel === id) return "active";
  if (openPanels?.has(id)) return "open";
  return "closed";
}
