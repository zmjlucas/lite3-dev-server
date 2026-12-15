import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { setTheme as setNativeTheme } from "@tauri-apps/api/app";
import { applyTheme, readTheme, themeKey } from "./theme";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { isTauri } from "@tauri-apps/api/core";
import { TriangleAlert, X } from "lucide-react";
import { call, subscribe, type Profile, type StudioState } from "./bridge/client";
import { Workspace, type WorkspaceHandle } from "./workspace/Workspace";
import type { PanelId } from "./workspace/presets";
import { SessionContext, defaultProfile, emptyState, permissions } from "./session";
import ActivityBar from "./ActivityBar";
import TopBar, { Confirm } from "./TopBar";
import StatusBar from "./StatusBar";
import Connection from "./panels/Connection";
import Deployment from "./panels/Deployment";
import Diagnostics from "./panels/Diagnostics";
import Logs from "./panels/Logs";
import DogStatus from "./panels/DogStatus";
import ArmStatus from "./panels/ArmStatus";
import TelemetryPlots from "./panels/TelemetryPlots";
import DogControl from "./panels/DogControl";
import ArmControl from "./panels/ArmControl";
import SpeakerControl from "./panels/SpeakerControl";
import Repl from "./panels/Repl";
import External from "./panels/External";
import "./studio.css";

const panels = {
  connection: Connection, deployment: Deployment, diagnostics: Diagnostics, logs: Logs,
  dogStatus: DogStatus, armStatus: ArmStatus, plots: TelemetryPlots,
  dogControl: DogControl, armControl: ArmControl, speaker: SpeakerControl, repl: Repl,
};

export default function App() {
  const [theme, setTheme] = useState(readTheme);
  useLayoutEffect(() => {
    applyTheme(document, theme);
    if (isTauri()) void setNativeTheme(theme).catch(console.error);
  }, [theme]);

  const workspace = useRef<WorkspaceHandle>(null);
  const [state, setState] = useState<StudioState>(emptyState);
  const [selected, setSelected] = useState<Profile>();
  const [logs, setLogs] = useState<string[]>([]);
  const [progress, setProgress] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [confirmQuit, setConfirmQuit] = useState(false);
  const [exited, setExited] = useState(false);
  const active = useRef(state);
  active.current = state;

  const log = useCallback((message: string) => {
    const timestamp = new Date().toLocaleTimeString();
    setLogs(old => [...old.slice(-499), timestamp + "  " + message]);
  }, []);
  const run = useCallback(async (method: string, params: Record<string, unknown> = {}) => {
    try {
      if (method === "service") setProgress([]);
      if (method === "take_control" || method === "connect") {
        setState(old => ({ ...old, busy: method }));
      }
      const result = await call(method, params);
      if (method === "execute" && params.method !== "dog.velocity") {
        log(String(params.method) + " · " + (result?.phase ?? "Submitted"));
      }
      return result ?? null;
    } catch (reason) {
      log(String(reason));
      setError(String(reason));
      return undefined;
    } finally {
      if (["connect", "take_control", "disconnect", "save_profile", "release", "reset"].includes(method)) {
        void call<StudioState>("state").then(setState).catch(reason => setError(String(reason)));
      }
    }
  }, [log]);

  const quit = useCallback(async () => {
    setConfirmQuit(false);
    if (active.current.controlling && (await run("release")) === undefined) return;
    if (!exited && (await run("shutdown")) === undefined) return;
    await getCurrentWindow().destroy();
  }, [exited, run]);

  useEffect(() => {
    if (!isTauri()) return;
    const unlisten = getCurrentWindow().onCloseRequested(event => {
      event.preventDefault();
      if (permissions(active.current).confirmQuit) setConfirmQuit(true);
      else void quit();
    });
    return () => { void unlisten.then(stop => stop()); };
  }, [quit]);

  useEffect(() => {
    if (!isTauri()) return;
    const stop = subscribe(msg => {
      if (msg.event === "state") setState(msg.data);
      if (msg.event === "log") log(String(msg.data));
      if (msg.event === "progress") setProgress(old => [...old.slice(-99), String(msg.data)]);
      if (msg.event === "exit") {
        setExited(true);
        setState(emptyState);
        setError("The SDK process closed. Check the robot and restart Studio.");
      }
    });
    void call<StudioState>("state").then(setState).catch(reason => setError(String(reason)));
    return stop;
  }, [log]);

  const profile = selected ?? state.profile ?? state.profiles[0] ?? defaultProfile;
  function renderPanel(id: PanelId) {
    const Panel = panels[id as keyof typeof panels];
    return Panel ? <Panel/> : <External id={id} state={state}/>;
  }

  return <SessionContext.Provider value={{
    state, profile, logs, progress, run,
    edit: value => { if (permissions(state).canEdit) setSelected(value); },
    open: id => workspace.current?.openPanel(id),
  }}>
    <main className="studio-app">
      <TopBar/>
      {(error || state.error) && <div role="alert" className="alert">
        <TriangleAlert size={15}/><span>{error || state.error}</span>
        {error && <button aria-label="Dismiss" onClick={() => setError("")}><X size={14}/></button>}
      </div>}
      <div className="workbench">
        <ActivityBar theme={theme} onChange={value => {
          localStorage.setItem(themeKey, value);
          setTheme(value);
        }}/>
        <Workspace theme={theme} ref={workspace} renderPanel={renderPanel} detachedHeader={<TopBar detached/>}/>
      </div>
      <StatusBar/>
    </main>
    {confirmQuit && <Confirm title="Quit Lite3 Studio" accept={state.modified ? "Discard and quit" : "Stop and quit"}
      close={() => setConfirmQuit(false)} submit={() => void quit()}>
      {state.modified && <p>Discard unsaved sequence edits? Cancel to save your changes first.</p>}
      {state.recording && <p>Studio will finish the recording before it closes.</p>}
      {state.controlling && <p>Stop Studio work and release control before exit. Verify physical standstill.</p>}
    </Confirm>}
  </SessionContext.Provider>;
}
