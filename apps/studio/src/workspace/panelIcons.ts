import {
  Activity, Aperture, Cctv, ChartSpline, CircleDot, Code2, Dog, FileClock, ListOrdered, Network,
  PackageOpen, ScanLine, ScrollText, Terminal, Video, Volume2, Wrench, type LucideIcon,
} from "lucide-react";
import type { PanelId } from "./presets";

export const panelIcons: Record<PanelId, LucideIcon> = {
  wide: Cctv, armCamera: Video, rgb: Aperture, depth: ScanLine,
  dogStatus: Dog, armStatus: Wrench, plots: ChartSpline,
  dogControl: Dog, armControl: Wrench, speaker: Volume2,
  repl: Terminal, sequence: ListOrdered, python: Code2, timeline: FileClock,
  logs: ScrollText, connection: Network, deployment: PackageOpen, diagnostics: Activity, recording: CircleDot,
};
