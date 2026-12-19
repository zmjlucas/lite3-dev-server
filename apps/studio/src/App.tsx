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
import CommandPalette from "./CommandPalette";
import { buildCommands, shouldIgnoreGlobalShortcut } from "./paletteCommands";
import UtilityWindow, {
  closeUtilityWindowByLabel,
  openUtilityPopup,
  type UtilityPopupHandle,
  type UtilityWindowKind,
} from "./UtilityWindow";
import Home from "./Home";
import { Tutorial, type TutorialStage } from "./Tutorial";
import ActivityBar from "./ActivityBar";
import TopBar, { Confirm } from "./TopBar";
import StatusBar from "./StatusBar";
import { SettingsContent } from "./Settings";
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

type UtilityEntry = { open: boolean; focusSeq: number; handle: UtilityPopupHandle | null };
type UtilityWindowState = Record<UtilityWindowKind, UtilityEntry>;

const utilitySpecs: Record<UtilityWindowKind, { title: string; width: number; height: number }> = {
  connection: { title: "Connection", width: 520, height: 600 },
  deployment: { title: "Service Setup & Deployment", width: 560, height: 640 },
  settings: { title: "Settings", width: 460, height: 560 },
};

const initialUtilityWindows: UtilityWindowState = {
  connection: { open: false, focusSeq: 0, handle: null },
  deployment: { open: false, focusSeq: 0, handle: null },
  settings: { open: false, focusSeq: 0, handle: null },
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
  const [utilityWindows, setUtilityWindows] = useState<UtilityWindowState>(initialUtilityWindows);
  const utilityRef = useRef(utilityWindows);
  utilityRef.current = utilityWindows;
  const themeRef = useRef(theme);
  themeRef.current = theme;
  const active = useRef(state);
  active.current = state;

  const openUtility = useCallback((kind: UtilityWindowKind) => {
    const existing = utilityRef.current[kind];
    if (existing.open && (!existing.handle || !existing.handle.popup.closed)) {
      existing.handle?.focus();
      setUtilityWindows(prev => ({
        ...prev,
        [kind]: { ...prev[kind], focusSeq: prev[kind].focusSeq + 1 },
      }));
      return;
    }
    const spec = utilitySpecs[kind];
    // Open synchronously inside the user gesture so macOS WKWebView allows the native window.
    const handle = openUtilityPopup(kind, spec.title, spec.width, spec.height, themeRef.current);
    setUtilityWindows(prev => ({
      ...prev,
      [kind]: { open: true, focusSeq: prev[kind].focusSeq + 1, handle },
    }));
  }, []);

  const closeUtility = useCallback((kind: UtilityWindowKind) => {
    setUtilityWindows(prev => ({
      ...prev,
      [kind]: { ...prev[kind], open: false, handle: null },
    }));
  }, []);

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
      if (closeUtilityWindowByLabel(label)) return;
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
        setError("SDK worker stopped unexpectedly. Restart Studio to reconnect.");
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
  const openSettings = useCallback(() => openUtility("settings"), [openUtility]);
  const openDeployment = useCallback(() => openUtility("deployment"), [openUtility]);
  const settings = {
    theme,
    onChange: updateTheme,
    replay: replayTutorial,
    onOpen: openSettings,
  };

  const openTarget = useCallback((id: PanelId) => {
    if (id === "connection") {
      openUtility("connection");
      return;
    }
    if (id === "deployment") {
      openUtility("deployment");
      return;
    }
    if (home) setTool(id);
    else workspace.current?.openPanel(id);
  }, [home, openUtility]);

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
    openPanel: openTarget,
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
    openSettings,
    replayTutorial,
  }), [home, theme, workspaceSummary, openTarget, updateTheme, openSettings, replayTutorial]);

  const interrupted = permissions(state).interrupted;
  const message = interrupted ? "Connection lost. " + state.error : error || state.error;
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
    open: openTarget,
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
            activePanel={workspaceSummary?.activePanel} onOpenPalette={() => setPaletteOpen(true)}
            onOpenDeployment={openDeployment}/>
          <Workspace key={state.reviewing ? "playback" : "live"} playback={state.reviewing}
            theme={theme} ref={workspace} viewMenu={viewMenu} onSummary={setWorkspaceSummary}
            renderPanel={renderPanel}/>
        </div>
        <StatusBar/>
      </>}
      {!checkingInstall && !exited && !state.reviewing && !interrupted && !tool &&
        <Tutorial key={stage} stage={stage} viewMenu={!!viewMenu} replay={tutorial === stage} close={() => setTutorial(undefined)}/>}
    </main>
    <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} commands={paletteCommands}/>
    {utilityWindows.connection.open && (
      <UtilityWindow
        title={utilitySpecs.connection.title}
        handle={utilityWindows.connection.handle}
        theme={theme}
        focusSeq={utilityWindows.connection.focusSeq}
        onClose={() => closeUtility("connection")}
      >
        <Connection />
      </UtilityWindow>
    )}
    {utilityWindows.deployment.open && (
      <UtilityWindow
        title={utilitySpecs.deployment.title}
        handle={utilityWindows.deployment.handle}
        theme={theme}
        focusSeq={utilityWindows.deployment.focusSeq}
        onClose={() => closeUtility("deployment")}
      >
        <Deployment />
      </UtilityWindow>
    )}
    {utilityWindows.settings.open && (
      <UtilityWindow
        title={utilitySpecs.settings.title}
        handle={utilityWindows.settings.handle}
        theme={theme}
        focusSeq={utilityWindows.settings.focusSeq}
        onClose={() => closeUtility("settings")}
      >
        <SettingsContent {...settings} onClose={() => {
          utilityWindows.settings.handle?.close();
          closeUtility("settings");
        }} />
      </UtilityWindow>
    )}
    </ArmSettingsProvider>
    {challenge && <HostKey key={challenge.key.host} request={challenge}/>}
    {confirmQuit && <Confirm title="Quit Lite3 Studio" accept={state.modified ? "Discard and quit" : "Quit"}
      close={() => setConfirmQuit(false)} submit={() => void quit()}>
      {state.modified && <p>Unsaved sequence changes will be lost.</p>}
      {state.recording && <p>The active recording will be saved before exit.</p>}
      {state.controlling && <p>Control will be stopped and released before exit.</p>}
    </Confirm>}
  </SessionContext.Provider></ToastProvider>;
}
