import { useLayoutEffect, useMemo, useState } from "react";
import { Download, Save, Upload, RotateCcw, Plus, LayoutGrid } from "lucide-react";
import { presets, titles, type PanelId, type Preset } from "./presets";
import type { WorkspaceHandle } from "./Workspace";
import { layoutCommands, savedLayouts, type LayoutCommands } from "./layoutCommands";
import type { ViewMenu } from "./viewMenu";
import Dropdown from "../Dropdown";
import { panelIcons } from "./panelIcons";

interface Props {
  controller?: WorkspaceHandle;
  current: Preset;
  menu?: ViewMenu;
  report: (text: string) => void;
}

export function LayoutControls({ controller, current, menu, report }: Props) {
  const [editing, setEditing] = useState(false);
  const [names, setNames] = useState(savedLayouts);
  const commands = useMemo(() => controller && layoutCommands(controller, current, () => setEditing(true), report),
    [controller, current, report]);

  useLayoutEffect(() => { menu?.update(commands, names); }, [menu, commands, names]);
  useLayoutEffect(() => () => menu?.update(), [menu]);

  return <>
    {!menu && <div className="layout-bar">
      <LayoutGrid size={14} />
      {presets.map(name => <button type="button" key={name} aria-pressed={current === name}
        onClick={() => commands?.select(name)}>{name}</button>)}
      <Dropdown className="panel-picker" label="Add panel" icon={Plus} value="" placeholder="Panel"
        onChange={value => commands?.addPanel(value as PanelId)}
        options={Object.entries(titles).map(([value, label]) => ({ value, label, icon: panelIcons[value as PanelId] }))}/>
      <div style={{ flex: 1 }} />
      <Dropdown className="saved-layouts" label="Saved layouts" value="" placeholder="Saved layouts"
        icon={LayoutGrid} options={names.map(value => ({ value, label: value }))}
        onChange={name => commands?.load(name)}/>
      <button type="button" title="Save named layout" onClick={commands?.showSave}><Save size={14}/></button>
      <button type="button" title="Import layout" onClick={commands?.importLayout}><Upload size={14}/></button>
      <button type="button" title="Export layout" onClick={commands?.exportLayout}><Download size={14}/></button>
      <button type="button" title="Reset preset" onClick={commands?.reset}><RotateCcw size={14}/></button>
    </div>}
    {editing && commands && <SaveLayout commands={commands} close={() => setEditing(false)}
      saved={() => setNames(savedLayouts())}/>}
  </>;
}

function SaveLayout({ commands, close, saved }: { commands: LayoutCommands; close(): void; saved(): void }) {
  const [name, setName] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [error, setError] = useState("");

  function save(replace: boolean) {
    try {
      const result = commands.save(name, replace);
      if (result === "confirm") setConfirm(true);
      if (result === "saved") {
        saved();
        close();
      }
    } catch (reason) { setError(String(reason)); }
  }

  return <dialog open className="save-layout" aria-label="Save Layout"
    onKeyDown={event => { if (event.key === "Escape") close(); }}>
    <form className="stack" onSubmit={event => {
      event.preventDefault();
      if (!confirm) save(false);
    }}>
      <h2>Save Layout</h2>
      <label>Layout name<input autoFocus value={name} onChange={event => {
        setName(event.target.value);
        setConfirm(false);
        setError("");
      }}/></label>
      {confirm && <p role="alert">Replace “{name.trim()}”?</p>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="row end">
        <button type="button" onClick={close}>Cancel</button>
        {confirm
          ? <button type="button" className="danger" onClick={() => save(true)}>Replace</button>
          : <button type="submit" className="primary" disabled={!name.trim()}>Save</button>}
      </div>
    </form>
  </dialog>;
}
