import { useState } from "react";
import { Activity, Cctv, ChevronLeft, ChevronRight, CircleDot, Dog, FileClock, ListOrdered,
  Network, PackageOpen, ScrollText, Terminal, Volume2, Wrench } from "lucide-react";
import { titles } from "./workspace/presets";
import Settings, { type SettingsProps } from "./Settings";
import { useSession } from "./session";

const items = [
  ["connection", Network], ["deployment", PackageOpen], ["diagnostics", Activity],
  ["wide", Cctv], ["dogControl", Dog], ["armControl", Wrench], ["speaker", Volume2],
  ["sequence", ListOrdered], ["recording", CircleDot], ["timeline", FileClock],
  ["repl", Terminal], ["logs", ScrollText],
] as const;

export default function ActivityBar(props: SettingsProps) {
  const { open } = useSession();
  const [expanded, setExpanded] = useState(false);
  const Toggle = expanded ? ChevronLeft : ChevronRight;
  return <nav className={"sidebar" + (expanded ? " expanded" : "")}>
    {items.map(([id, Icon]) =>
      <button key={id} title={titles[id]} onClick={() => open(id)}>
        <Icon size={17} strokeWidth={1.7}/>{expanded && titles[id]}</button>)}
    <Settings {...props} expanded={expanded}/>
    <button title="Toggle side bar" onClick={() => setExpanded(!expanded)}><Toggle size={16}/></button>
  </nav>;
}
