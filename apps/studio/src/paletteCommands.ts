import type { Theme } from "./theme";
import { presets, titles, type PanelId, type Preset } from "./workspace/presets";

export type CommandGroup = "Presets" | "Panels" | "Layouts" | "Appearance" | "App";

export type PaletteCommand = {
  id: string;
  group: CommandGroup;
  label: string;
  detail?: string;
  shortcut?: string;
  badge?: string;
  keywords?: string[];
  run(): void;
};

export type PaletteContext = {
  home: boolean;
  theme: Theme;
  preset?: Preset;
  openPanels?: ReadonlySet<PanelId>;
  savedLayouts?: string[];
  openPanel(id: PanelId): void;
  selectPreset?(name: Preset): void;
  loadLayout?(name: string): void;
  saveLayout?(): void;
  importLayout?(): void;
  exportLayout?(): void;
  resetPreset?(): void;
  toggleTheme(): void;
  openSettings(): void;
  replayTutorial?(): void;
};

const homePanels: readonly PanelId[] = [
  "connection",
  "sequence",
  "deployment",
  "diagnostics",
  "logs",
];

const panelKeywords: Record<PanelId, string[]> = {
  wide: ["camera", "video", "feed", "stream", "optics"],
  armCamera: ["camera", "video", "wrist", "optics"],
  rgb: ["camera", "realsense", "color", "video"],
  depth: ["camera", "realsense", "range", "distance"],
  dogStatus: ["telemetry", "orientation", "velocity", "posture", "state"],
  armStatus: ["telemetry", "joints", "angles", "state"],
  plots: ["charts", "graphs", "sparklines", "metrics", "telemetry"],
  dogControl: ["drive", "posture", "keyboard", "pad", "quadruped"],
  armControl: ["joints", "targets", "pose", "slider", "manipulator"],
  speaker: ["audio", "sound", "voice"],
  repl: ["terminal", "console", "interactive", "prompt"],
  sequence: ["program", "authoring", "steps", "motion", "editor"],
  python: ["code", "script", "export", "preview"],
  timeline: ["playback", "recording", "scrub", "review"],
  logs: ["events", "history", "messages", "console"],
  connection: ["robot", "profile", "ssh", "network", "endpoint"],
  deployment: ["service", "install", "upgrade", "setup", "systemd"],
  diagnostics: ["protocol", "version", "compatibility", "health"],
  recording: ["capture", "mcap", "jsonl", "zip", "bookmark"],
};

const presetDetails: Record<Preset, string> = {
  Monitor: "Cameras, dog/arm status, and telemetry plots",
  Control: "Live drive, arm targets, speaker, and REPL",
  Teach: "Sequence editor, arm targets, and Python preview",
  Review: "Playback timeline, recording, plots, and logs",
};

function shortcutPrefix(): string {
  const platform = typeof navigator !== "undefined" ? navigator.platform : "";
  return /Mac|iPhone|iPad|iPod/i.test(platform) ? "⌘" : "Ctrl+";
}

export function buildCommands(ctx: PaletteContext): PaletteCommand[] {
  const commands: PaletteCommand[] = [];
  const mod = shortcutPrefix();

  if (!ctx.home) {
    if (ctx.selectPreset) {
      const selectPreset = ctx.selectPreset;
      presets.forEach((name, index) => {
        commands.push({
          id: `preset:${name.toLowerCase()}`,
          group: "Presets",
          label: `Switch to ${name}`,
          detail: presetDetails[name],
          shortcut: `${mod}${index + 1}`,
          badge: ctx.preset === name ? "Active" : undefined,
          keywords: ["preset", "workspace", name.toLowerCase()],
          run: () => selectPreset(name),
        });
      });
    }

    for (const id of Object.keys(titles) as PanelId[]) {
      commands.push({
        id: `panel:${id}`,
        group: "Panels",
        label: titles[id],
        badge: ctx.openPanels?.has(id) ? "Open" : undefined,
        keywords: ["panel", "open", "focus", ...panelKeywords[id]],
        run: () => ctx.openPanel(id),
      });
    }

    if (ctx.loadLayout) {
      const loadLayout = ctx.loadLayout;
      for (const name of ctx.savedLayouts ?? []) {
        commands.push({
          id: `layout:load:${name}`,
          group: "Layouts",
          label: `Load layout: ${name}`,
          detail: "Saved workspace layout",
          keywords: ["layout", "load", "saved", name.toLowerCase()],
          run: () => loadLayout(name),
        });
      }
    }

    if (ctx.saveLayout) {
      const saveLayout = ctx.saveLayout;
      commands.push({
        id: "layout:save",
        group: "Layouts",
        label: "Save current layout…",
        keywords: ["layout", "save", "store"],
        run: () => saveLayout(),
      });
    }

    if (ctx.importLayout) {
      const importLayout = ctx.importLayout;
      commands.push({
        id: "layout:import",
        group: "Layouts",
        label: "Import layout…",
        keywords: ["layout", "import", "json", "file"],
        run: () => importLayout(),
      });
    }

    if (ctx.exportLayout) {
      const exportLayout = ctx.exportLayout;
      commands.push({
        id: "layout:export",
        group: "Layouts",
        label: "Export layout…",
        keywords: ["layout", "export", "json", "file"],
        run: () => exportLayout(),
      });
    }

    if (ctx.resetPreset) {
      const resetPreset = ctx.resetPreset;
      commands.push({
        id: "layout:reset",
        group: "Layouts",
        label: "Reset current preset",
        keywords: ["layout", "reset", "preset", "default"],
        run: () => resetPreset(),
      });
    }
  } else {
    for (const id of homePanels) {
      commands.push({
        id: `panel:${id}`,
        group: "Panels",
        label: titles[id],
        badge: ctx.openPanels?.has(id) ? "Open" : undefined,
        keywords: ["tool", "offline", "open", ...panelKeywords[id]],
        run: () => ctx.openPanel(id),
      });
    }
  }

  commands.push({
    id: "theme:toggle",
    group: "Appearance",
    label: ctx.theme === "light" ? "Switch to Dark theme" : "Switch to Light theme",
    keywords: ["theme", "appearance", "color", "light", "dark", "mode"],
    run: () => ctx.toggleTheme(),
  });

  commands.push({
    id: "app:settings",
    group: "App",
    label: "Open Settings",
    keywords: ["settings", "preferences", "theme", "arm defaults"],
    run: () => ctx.openSettings(),
  });

  if (ctx.replayTutorial) {
    const replayTutorial = ctx.replayTutorial;
    commands.push({
      id: "app:tutorial",
      group: "App",
      label: "Replay Tutorial",
      keywords: ["tutorial", "onboarding", "guide", "tour", "help"],
      run: () => replayTutorial(),
    });
  }

  return commands;
}

export function filterCommands(commands: readonly PaletteCommand[], query: string): PaletteCommand[] {
  const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (tokens.length === 0) return [...commands];
  return commands.filter(cmd => {
    const haystack = [cmd.label, cmd.detail ?? "", cmd.group, ...(cmd.keywords ?? [])]
      .join(" ")
      .toLowerCase();
    return tokens.every(token => haystack.includes(token));
  });
}

export function shouldIgnoreGlobalShortcut(target: EventTarget | null): boolean {
  if (!target || typeof target !== "object") return false;
  const el = target as {
    tagName?: unknown;
    isContentEditable?: unknown;
    closest?: (selector: string) => unknown;
  };
  const tag = typeof el.tagName === "string" ? el.tagName.toUpperCase() : "";
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  if (el.isContentEditable === true) return true;
  if (typeof el.closest === "function" && el.closest(".drive-pad")) return true;
  return false;
}
