import { useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { open, save } from "@tauri-apps/plugin-dialog";
import { Download, Save, Upload, RotateCcw, Plus, LayoutGrid } from "lucide-react";
import { presets, titles, type PanelId, type Preset } from "./presets";
import type { WorkspaceHandle } from "./Workspace";
import { readLayout } from "./layouts";

const prefix = "lite3.layout.";
const filters = [{ name: "Studio layout", extensions: ["json"] }];

interface Props {
  controller?: WorkspaceHandle;
  current: Preset;
  report: (text: string) => void;
}

export function LayoutBar({ controller, current, report }: Props) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState("");
  const names = Object.keys(localStorage).filter(key => key.startsWith(prefix)).sort();
  const failed = (error: unknown) => report(String(error));
  async function exchange(exporting: boolean) {
    if (exporting) {
      const path = await save({ filters, defaultPath: current + ".json" });
      if (path) await invoke("export_layout", { path, layout: JSON.stringify(controller?.saveLayout(), null, 2) });
    } else {
      const path = await open({ filters });
      if (path) controller?.restoreLayout(readLayout(await invoke<string>("import_layout", { path })));
    }
  }
  return <div className="layout-bar">
    <LayoutGrid size={14} />
    {presets.map(name => <button key={name} aria-pressed={current === name}
      onClick={() => controller?.preset(name)}>{name}</button>)}
    <div className="panel-picker"><Plus size={14}/> Panel
      <select aria-label="Add panel" value="" onChange={e => controller?.openPanel(e.target.value as PanelId, true)}>
        <option disabled value="">Add panel</option>
        {Object.entries(titles).map(([id, title]) => <option key={id} value={id}>{title}</option>)}
      </select>
    </div>
    <div style={{ flex: 1 }} />
    {editing ? <form className="row" onSubmit={e => {
      e.preventDefault();
      if (!name.trim() || !controller) return;
      localStorage.setItem(prefix + name.trim(), JSON.stringify(controller.saveLayout()));
      setEditing(false);
      setName("");
    }}>
      <input autoFocus aria-label="Layout name" placeholder="Layout name" value={name}
        onChange={e => setName(e.target.value)} onKeyDown={e => { if (e.key === "Escape") setEditing(false); }}/>
      <button type="submit">Save</button>
    </form> : <select aria-label="Saved layouts" value="" onChange={e => {
      try { controller?.restoreLayout(readLayout(localStorage.getItem(e.target.value)!)); }
      catch (error) { failed(error); }
    }}>
      <option value="" disabled>Saved layouts</option>
      {names.map(key => <option key={key} value={key}>{key.slice(prefix.length)}</option>)}
    </select>}
    <button title="Save named layout" onClick={() => setEditing(!editing)}><Save size={14}/></button>
    <button title="Import layout" onClick={() => void exchange(false).catch(failed)}><Upload size={14}/></button>
    <button title="Export layout" onClick={() => void exchange(true).catch(failed)}><Download size={14}/></button>
    <button title="Reset preset" onClick={() => controller?.preset(current, true)}><RotateCcw size={14}/></button>
  </div>;
}
