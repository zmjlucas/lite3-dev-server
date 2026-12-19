import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Download, Ellipsis, Plus, RotateCcw, Save, Upload } from "lucide-react";
import { presets, titles, workspacePanelIds, type PanelId, type Preset } from "./presets";
import type { WorkspaceHandle, WorkspaceSummary } from "./Workspace";
import { layoutCommands, savedLayouts, type LayoutCommands } from "./layoutCommands";
import type { ViewMenu } from "./viewMenu";
import Dropdown from "../Dropdown";
import { useToast } from "../Toast";
import { panelIcons } from "./panelIcons";

export interface LayoutHostState {
  commands?: LayoutCommands;
  savedNames: string[];
}

interface LayoutHostProps {
  controller?: WorkspaceHandle;
  current: Preset;
  menu?: ViewMenu;
  report: (text: string) => void;
  onState?(state: LayoutHostState): void;
}

function presetShortcut(index: number): string {
  const mac = typeof navigator !== "undefined" && /Mac|iPhone|iPad|iPod/i.test(navigator.platform);
  return mac ? `⌘${index + 1}` : `Ctrl+${index + 1}`;
}

export function PresetControls({ summary }: { summary?: WorkspaceSummary }) {
  if (!summary) return null;
  const { preset, commands, savedNames } = summary;
  const disabled = !commands;
  const layoutOptions = [
    ...savedNames.map(name => ({ value: `load:${name}`, label: name })),
    { value: "action:save", label: "Save layout…", icon: Save },
    { value: "action:import", label: "Import layout…", icon: Upload },
    { value: "action:export", label: "Export layout…", icon: Download },
    { value: "action:reset", label: "Reset preset", icon: RotateCcw },
  ];

  function handleLayoutAction(value: string) {
    if (!commands) return;
    if (value.startsWith("load:")) commands.load(value.slice(5));
    else if (value === "action:save") commands.showSave();
    else if (value === "action:import") void commands.importLayout();
    else if (value === "action:export") void commands.exportLayout();
    else if (value === "action:reset") commands.reset();
  }

  return (
    <fieldset className="preset-strip" aria-label="Workspace layout">
      <fieldset className="preset-buttons" aria-label="Workspace presets">
        {presets.map((name, index) => (
          <button
            type="button"
            key={name}
            aria-pressed={preset === name}
            disabled={disabled}
            title={`${name} (${presetShortcut(index)})`}
            onClick={() => commands?.select(name)}
          >
            {name}
          </button>
        ))}
      </fieldset>
      <Dropdown
        className="preset-compact"
        label="Workspace preset"
        value={preset}
        disabled={disabled}
        options={presets.map((name, index) => ({
          value: name,
          label: name,
          detail: presetShortcut(index),
        }))}
        onChange={value => commands?.select(value as Preset)}
      />
      <Dropdown
        className="panel-picker"
        label="Add panel"
        icon={Plus}
        value=""
        placeholder="Panel"
        disabled={disabled}
        onChange={value => commands?.addPanel(value as PanelId)}
        options={workspacePanelIds.map(value => ({
          value,
          label: titles[value],
          icon: panelIcons[value],
        }))}
      />
      <Dropdown
        className="layouts-menu"
        label="Layouts menu"
        icon={Ellipsis}
        value=""
        placeholder="Layouts"
        disabled={disabled}
        options={layoutOptions}
        onChange={handleLayoutAction}
      />
    </fieldset>
  );
}

export function LayoutHost({ controller, current, menu, report, onState }: LayoutHostProps) {
  const { notify } = useToast();
  const [editing, setEditing] = useState(false);
  const [names, setNames] = useState(savedLayouts);
  const onStateRef = useRef(onState);
  onStateRef.current = onState;

  const commands = useMemo<LayoutCommands | undefined>(() => {
    if (!controller) return undefined;
    const base = layoutCommands(controller, current, () => setEditing(true), report);
    return {
      ...base,
      save(name, replace) {
        const result = base.save(name, replace);
        if (result === "saved") notify(`Layout “${name.trim()}” saved`, "ok");
        return result;
      },
      async importLayout() {
        let restored = false;
        let hadError = false;
        const scopedController: WorkspaceHandle = {
          ...controller,
          restoreLayout(layout) {
            restored = true;
            controller.restoreLayout(layout);
          },
        };
        await layoutCommands(scopedController, current, () => setEditing(true), message => {
          hadError = true;
          report(message);
        }).importLayout();
        if (restored && !hadError) notify("Layout imported", "ok");
      },
      async exportLayout() {
        let savedForExport = false;
        let hadError = false;
        const scopedController: WorkspaceHandle = {
          ...controller,
          saveLayout() {
            savedForExport = true;
            return controller.saveLayout();
          },
        };
        await layoutCommands(scopedController, current, () => setEditing(true), message => {
          hadError = true;
          report(message);
        }).exportLayout();
        if (savedForExport && !hadError) notify("Layout exported", "ok");
      },
      reset() {
        try {
          base.reset();
          notify(`Reset ${current} preset`, "info");
        } catch (reason) {
          report(String(reason));
        }
      },
    };
  }, [controller, current, notify, report]);

  useLayoutEffect(() => {
    menu?.update(commands, names);
  }, [menu, commands, names]);
  useLayoutEffect(() => () => menu?.update(), [menu]);

  useEffect(() => {
    onStateRef.current?.({ commands, savedNames: names });
  }, [commands, names]);

  useEffect(() => () => {
    onStateRef.current?.({ savedNames: [] });
  }, []);

  if (!editing || !commands) return null;
  return (
    <SaveLayout
      commands={commands}
      close={() => setEditing(false)}
      saved={() => setNames(savedLayouts())}
    />
  );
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
