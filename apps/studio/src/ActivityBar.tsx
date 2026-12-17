import { useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { titles, type PanelId } from "./workspace/presets";
import { panelIcons } from "./workspace/panelIcons";
import Settings, { type SettingsProps } from "./Settings";
import { useSession } from "./session";

const items: PanelId[] = [
  "connection", "deployment", "diagnostics", "wide", "dogControl", "armControl",
  "speaker", "sequence", "recording", "timeline", "repl", "logs",
];

export default function ActivityBar(props: SettingsProps) {
  const { open } = useSession();
  const [expanded, setExpanded] = useState(false);
  const Toggle = expanded ? ChevronLeft : ChevronRight;
  return <nav className={"sidebar" + (expanded ? " expanded" : "")}>
    {items.map(id => {
      const Icon = panelIcons[id];
      return <button type="button" key={id} aria-label={titles[id]} title={titles[id]} data-panel={id} onClick={() => open(id)}>
        <Icon size={17} strokeWidth={1.7}/>{expanded && titles[id]}</button>;
    })}
    <Settings {...props} expanded={expanded}/>
    <button type="button" title="Toggle side bar" onClick={() => setExpanded(!expanded)}><Toggle size={16}/></button>
  </nav>;
}
