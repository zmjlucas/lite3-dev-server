import type { DockviewApi } from "dockview";

export const titles = {
  wide: "Wide Angle",
  armCamera: "Arm Camera",
  rgb: "RealSense RGB",
  depth: "Depth",
  dogStatus: "Dog Status",
  armStatus: "Arm Status",
  plots: "Telemetry Plots",
  dogControl: "Dog Control",
  armControl: "Arm Control",
  speaker: "Speaker Control",
  repl: "REPL",
  sequence: "Sequence Editor",
  python: "Python Preview",
  timeline: "Timeline",
  logs: "Logs",
  connection: "Connection",
  deployment: "Deployment",
  diagnostics: "Diagnostics",
  recording: "Recording",
};

export type PanelId = keyof typeof titles;
export const workspacePanelIds = (Object.keys(titles) as PanelId[]).filter(
  id => id !== "connection" && id !== "deployment",
);
export const presets = ["Monitor", "Control", "Teach", "Review"] as const;
export type Preset = typeof presets[number];
export const cameras: PanelId[] = ["wide", "armCamera", "rgb", "depth"];

export function panelType(id: string): PanelId {
  const [name, number, ...rest] = id.split("-");
  if (!Object.hasOwn(titles, name) || rest.length > 0 ||
      (number !== undefined && (!cameras.includes(name as PanelId) || !/^\d+$/.test(number)))) {
    throw new Error("Unknown panel in layout");
  }
  return name as PanelId;
}

export function panelInfo(id: string) {
  const component = panelType(id);
  return { id, component, title: titles[component] };
}

type Placement = [PanelId, PanelId?, ("right" | "below" | "within")?, number?];

// The first open tab in a group stays visible.
const panels: Record<Preset, Placement[]> = {
  Monitor: [
    ["wide"], ["armCamera", "wide", "within"], ["rgb", "wide", "within"], ["depth", "wide", "within"],
    ["dogStatus", "wide", "right", 320], ["armStatus", "dogStatus", "below"], ["plots", "armStatus", "within"],
  ],
  Control: [
    ["wide"], ["armControl", "wide", "right", 405], ["dogControl", "armControl", "within"],
    ["speaker", "armControl", "within"], ["repl", "wide", "below", 215],
    ["armCamera", "wide", "right"], ["dogStatus", "repl", "within"], ["armStatus", "repl", "within"],
  ],
  Teach: [
    ["sequence"], ["armControl", "sequence", "right", 405], ["dogControl", "armControl", "within"],
    ["armCamera", "armControl", "below"], ["python", "sequence", "below", 232],
    ["wide", "armCamera", "within"],
  ],
  Review: [
    ["timeline"], ["recording", "timeline", "right", 340], ["plots", "timeline", "below", 236],
    ["logs", "plots", "within"],
  ],
};

export function applyPreset(api: DockviewApi, preset: Preset) {
  api.clear();
  for (const [id, referencePanel, direction, size] of panels[preset]) {
    api.addPanel({
      ...panelInfo(id),
      position: referencePanel ? { referencePanel, direction } : undefined,
      inactive: direction === "within",
      initialWidth: direction === "right" ? size : undefined,
      initialHeight: direction === "below" ? size : undefined,
    });
  }
  api.getPanel(panels[preset][0][0])?.api.setActive();
}
