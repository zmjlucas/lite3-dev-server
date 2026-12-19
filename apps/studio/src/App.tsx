import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { setTheme as setNativeTheme } from "@tauri-apps/api/app";
import { applyTheme, readTheme, themeKey } from "./theme";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { isTauri } from "@tauri-apps/api/core";
import { TriangleAlert, X } from "lucide-react";
import { call, subscribe, type Profile, type StudioState } from "./bridge/client";
import { Workspace, type WorkspaceHandle, type WorkspaceSummary } from "./workspace/Workspace";
import { useViewMenu } from "./workspace/viewMenu";
import { presets, type PanelId } from "./workspace/presets";
import { SessionContext, emptyState, permissions, preferredProfile } from "./session";
import { ToastProvider } from "./Toast";
import CommandPalette from "./CommandPalette.tsx";
import { buildCommands, shouldIgnoreGlobalShortcut } from "./commandPalette";
import Home from "./Home";
import { Tutorial, type TutorialStage } from "./Tutorial";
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
import { ArmSettingsProvider } from "./arm/ArmSettings";
import { HostKey, type Challenge } from "./HostKey";
import { verifyRoute } from "./bridge/setup";
import { checkInstall, checkingInstall } from "./bridge/installation";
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
  const viewMenu = useViewMenu();
  const [state, setState] = useState<StudioState>(() => isTauri() ? { ...emptyState, busy: "startup" } : emptyState);
  const [selected, setSelected] = useState<Profile>();
  const [tool, setTool] = useState<PanelId>();
  const [tutorial, setTutorial] = useState<TutorialStage>();
  const [logs, setLogs] = useState<string[]>([]);
  const [progress, setProgress] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [challenge, setChallenge] = useState<Challenge>();
  const [confirmQuit, setConfirmQuit] = useState(false);
  const [exited, setExited] = useState(false);
  const [workspaceSummary, setWorkspaceSummary] = useState<WorkspaceSummary>();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const active = useRef(state);
  active.current = state;

  const log = useCallback((message: string) => {
    const timestamp = new Date().toLocaleTimeString();
    setLogs(old => [...old.slice(-499), timestamp + "  " + message]);
  }, []);
  const run = useCallback(async (method: string, params: Record<string, unknown> = {}) => {
    try {
      if (method === "connect" || method === "service") {
        setError("");
        setProgress([]);
        const verified = await verifyRoute(
          params.profile as Profile, params.password as string | undefined, method === "service",
          key => new Promise(resolve => setChallenge({
            key, answer(accepted) { setChallenge(undefined); resolve(accepted); },
          })),
        );
        if (!verified) return undefined;
      }
      if (method === "connect") setTool(undefined);
      if (method === "take_control" || method === "connect") {
        setState(old => ({ ...old, busy: method }));
      }
      const result = await call(method, params);
      if (method === "execute" && params.method !== "dog.velocity" && !result?.confirmation) {
        log(String(params.method) + " · " + (result?.phase ?? "Submitted"));
      }
      return result ?? null;
    } catch (reason) {
      if (method === "connect") setState(old => ({ ...old, busy: null }));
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
    const main = getCurrentWindow();
    const closePanel = main.listen<string>("studio-close-panel", ({ payload: label }) => {
      if (workspace.current?.handleClosePanel(label)) return;
      if (label === main.label) void main.close();
    });
    const unlisten = main.onCloseRequested(event => {
      event.preventDefault();
      if (permissions(active.current).confirmQuit) setConfirmQuit(true);
      else void quit();
    });
    return () => {
      void closePanel.then(stop => stop());
      void unlisten.then(stop => stop());
    };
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
    void call<StudioState>("state").then(initial => {
      setState(initial);
      if (checkingInstall) return checkInstall(initial, setTool);
    }).catch(reason => {
      setState(emptyState);
      setError(String(reason));
    });
    return stop;
  }, [log]);

  const profile = state.profile ?? selected ?? preferredProfile(state.profiles);
  const home = !state.connected && !state.reviewing;
  const stage = home ? "welcome" : "workspace";
  const updateTheme = useCallback((value: typeof theme) => {
    localStorage.setItem(themeKey, value);
    setTheme(value);
  }, []);
  const canReplay = !state.reviewing && !state.busy && !tool;
  const replayTutorial = useMemo(
    () => (canReplay ? () => setTutorial(stage) : undefined),
    [canReplay, stage],
  );
  const settings = {
    theme,
    onChange: updateTheme,
    replay: replayTutorial,
  };

  useEffect(() => {
    if (home) setWorkspaceSummary(undefined);
  }, [home]);

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented || event.altKey || event.shiftKey || !(event.metaKey || event.ctrlKey)) return;
      if (document.querySelector("dialog:modal")) return;
      if (event.target instanceof Element && event.target.closest("dialog[open]")) return;
      if (shouldIgnoreGlobalShortcut(event.target)) return;
      const key = event.key.toLowerCase();
      if (key === "k") {
        event.preventDefault();
        setPaletteOpen(open => !open);
        return;
      }
      if (!home && ["1", "2", "3", "4"].includes(key)) {
        const select = workspaceSummary?.commands?.select;
        const targetPreset = presets[Number(key) - 1];
        if (select && targetPreset) {
          event.preventDefault();
          select(targetPreset);
        }
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [home, workspaceSummary]);

  const paletteCommands = useMemo(() => buildCommands({
    home,
    theme,
    preset: workspaceSummary?.preset,
    openPanels: workspaceSummary?.openPanels,
    savedLayouts: workspaceSummary?.savedNames,
    openPanel: id => home ? setTool(id) : workspace.current?.openPanel(id),
    selectPreset: workspaceSummary?.commands?.select,
    loadLayout: workspaceSummary?.commands?.load,
    saveLayout: workspaceSummary?.commands?.showSave,
    importLayout: workspaceSummary?.commands?.importLayout
      ? () => void workspaceSummary.commands?.importLayout()
      : undefined,
    exportLayout: workspaceSummary?.commands?.exportLayout
      ? () => void workspaceSummary.commands?.exportLayout()
      : undefined,
    resetPreset: workspaceSummary?.commands?.reset,
    toggleTheme: () => updateTheme(theme === "light" ? "dark" : "light"),
    openSettings: () => {
      try {
        (document.getElementById("settings") as HTMLElement | null)?.showPopover?.();
      } catch {
        // Ignore if popover is unavailable or already open.
      }
    },
    replayTutorial,
  }), [home, theme, workspaceSummary, updateTheme, replayTutorial]);

  const interrupted = permissions(state).interrupted;
  const message = interrupted ? "Connection interrupted. Robot status is unavailable. " + state.error : error || state.error;
  const alert = message && <div role="alert" className="alert">
    <TriangleAlert size={15}/><span>{message}</span>
    {error && !interrupted && <button type="button" aria-label="Dismiss" onClick={() => setError("")}><X size={14}/></button>}
  </div>;
  function renderPanel(id: PanelId) {
    const Panel = panels[id as keyof typeof panels];
    return Panel ? <Panel/> : <External id={id} state={state}/>;
  }

  return <ToastProvider><SessionContext.Provider value={{
    state, profile, logs, progress, run,
    edit: value => { if (permissions(state).canEdit) setSelected(value); },
    open: id => home ? setTool(id) : workspace.current?.openPanel(id),
  }}>
    <ArmSettingsProvider controlling={state.controlling}>
    <main className="studio-app">
      {home ? <Home {...settings} tool={tool} back={() => setTool(tool === "python" ? "sequence" : undefined)}
        alert={alert} exited={exited} onError={setError} onOpenPalette={() => setPaletteOpen(true)}>
        {(tool === "sequence" || tool === "python") &&
          <div className="home-editor" hidden={tool === "python"}>{renderPanel("sequence")}</div>}
        {tool && tool !== "sequence" && renderPanel(tool)}
      </Home> : <>
        <TopBar workspace={workspaceSummary}/>
        {alert}
        <div className="workbench">
          <ActivityBar {...settings} openPanels={workspaceSummary?.openPanels}
            activePanel={workspaceSummary?.activePanel} onOpenPalette={() => setPaletteOpen(true)}/>
          <Workspace key={state.reviewing ? "playback" : "live"} playback={state.reviewing}
            theme={theme} ref={workspace} viewMenu={viewMenu} onSummary={setWorkspaceSummary}
            renderPanel={renderPanel} detachedHeader={<TopBar detached/>}/>
        </div>
        <StatusBar/>
      </>}
      {!checkingInstall && !exited && !state.reviewing && !interrupted && !tool &&
        <Tutorial key={stage} stage={stage} viewMenu={!!viewMenu} replay={tutorial === stage} close={() => setTutorial(undefined)}/>}
    </main>
    <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} commands={paletteCommands}/>
    </ArmSettingsProvider>
    {challenge && <HostKey key={challenge.key.host} request={challenge}/>}
    {confirmQuit && <Confirm title="Quit Lite3 Studio" accept={state.modified ? "Discard and quit" : "Stop and quit"}
      close={() => setConfirmQuit(false)} submit={() => void quit()}>
      {state.modified && <p>Discard unsaved sequence edits? Cancel to save your changes first.</p>}
      {state.recording && <p>Studio will finish the recording before it closes.</p>}
      {state.controlling && <p>Stop Studio work and release control before exit. Verify physical standstill.</p>}
    </Confirm>}
  </SessionContext.Provider></ToastProvider>;
}
