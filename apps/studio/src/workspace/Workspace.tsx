import { createContext, forwardRef, useCallback, useEffect, useLayoutEffect, useImperativeHandle, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { createDockview, DefaultTab, type DockviewApi, type DockviewGroupPanel } from "dockview";
import { ArrowUpRight, Dog, PanelTopOpen, Wrench } from "lucide-react";
import { adaptLayout, readLayout, type CameraView, type WorkspaceLayout } from "./layouts";
import { applyPreset, cameras, panelInfo, panelType, type PanelId, type Preset } from "./presets";
import { applyTheme, dockviewTheme, type Theme } from "../theme";
import { StudioWindows, workAreas } from "./windows";
import { createClosePanelHandler } from "./closePanel";
import { LayoutHost, type LayoutHostState } from "./LayoutBar";
import type { LayoutCommands } from "./layoutCommands";
import type { ViewMenu } from "./viewMenu";
import "dockview/dist/styles/dockview.css";
import "./workspace.css";

export type WorkspaceSummary = {
  preset: Preset;
  commands?: LayoutCommands;
  savedNames: string[];
  openPanels: ReadonlySet<PanelId>;
  activePanel?: PanelId;
};

export interface WorkspaceHandle {
  saveLayout(): WorkspaceLayout;
  restoreLayout(layout: WorkspaceLayout): void;
  detach(panelId: string): Promise<void>;
  dock(panelId: string): void;
  openPanel(id: PanelId, duplicate?: boolean): void;
  handleClosePanel(label: string): boolean;
  preset(name: Preset, reset?: boolean): void;
}

interface Props {
  theme: Theme;
  viewMenu?: ViewMenu;
  playback?: boolean;
  onSummary?(summary: WorkspaceSummary): void;
  renderPanel(id: PanelId): ReactNode;
  detachedHeader: ReactNode;
}
type ViewOptions = {
  initial?: CameraView;
  save(value: CameraView): void;
  watchVisibility(update: (visible: boolean, maximized: boolean) => void): (() => void) | undefined;
};
export const CameraOptions = createContext<ViewOptions | undefined>(undefined);
export const PanelZoom = createContext<(expand: boolean) => void>(() => {});

type Slot = {
  key?: number;
  element: HTMLElement;
  icon?: ReactNode;
  panel?: PanelId;
  group?: DockviewGroupPanel;
  options?: ViewOptions;
  zoom?: (expand: boolean) => void;
};

export const Workspace = forwardRef<WorkspaceHandle, Props>(function Workspace({ renderPanel, detachedHeader, theme, playback, viewMenu, onSummary }, ref) {
  const container = useRef<HTMLDivElement>(null);
  const dock = useRef<DockviewApi | null>(null);
  const activeTheme = useRef(theme);
  const onSummaryRef = useRef(onSummary);
  onSummaryRef.current = onSummary;
  useLayoutEffect(() => {
    activeTheme.current = theme;
    const api = dock.current;
    if (!api) return;
    api.updateOptions({ theme: dockviewTheme(theme) });
    for (const popup of api.getPopouts()) applyTheme(popup.window.document, theme);
  }, [theme]);

  const [slots, setSlots] = useState<Slot[]>([]);
  const initialPreset = playback ? "Review" : "Monitor";
  const [preset, setPreset] = useState<Preset>(initialPreset);
  const [error, setError] = useState("");
  const [controller, setController] = useState<WorkspaceHandle>();
  const [layoutState, setLayoutState] = useState<LayoutHostState>(() => ({ savedNames: [] }));
  const [panelState, setPanelState] = useState<{ openPanels: ReadonlySet<PanelId>; activePanel?: PanelId }>(
    () => ({ openPanels: new Set() }),
  );
  const handleLayoutState = useCallback((next: LayoutHostState) => {
    setLayoutState(next);
  }, []);
  useImperativeHandle(ref, () => controller!, [controller]);

  const summary = useMemo<WorkspaceSummary>(() => ({
    preset,
    commands: layoutState.commands,
    savedNames: layoutState.savedNames,
    openPanels: panelState.openPanels,
    activePanel: panelState.activePanel,
  }), [preset, layoutState.commands, layoutState.savedNames, panelState.openPanels, panelState.activePanel]);

  useEffect(() => {
    onSummaryRef.current?.(summary);
  }, [summary]);

  useEffect(() => () => {
    onSummaryRef.current?.({ preset: initialPreset, savedNames: [], openPanels: new Set() });
  }, [initialPreset]);

  useEffect(() => {
    const latest = playback ? "lite3.playback" : "lite3.workspace";
    const layoutKey = (preset: Preset, displays: string) => [latest, preset, displays].join(".");
    let current: Preset = initialPreset;
    let busy = true;
    let disposed = false;
    let timer = 0;
    let screens = "";
    const report = (reason: unknown) => setError(String(reason));
    const windows = new StudioWindows(scheduleSave);
    function scheduleSave() {
      window.clearTimeout(timer);
      if (!busy && !disposed) timer = window.setTimeout(persist, 200);
    }

    let views: Record<string, CameraView> = {};
    const editors = new Map<string, HTMLElement>();
    let nextKey = 1;
    function mount(slot: Slot) {
      slot.key = nextKey++;
      setSlots(old => [...old, slot]);
      return {
        element: slot.element,
        dispose: () => setSlots(old => old.filter(item => item !== slot)),
      };
    }

    const api: DockviewApi = createDockview(container.current!, {
      theme: dockviewTheme(activeTheme.current),
      dndStrategy: "html5",
      popoutUrl: "/popout.html",
      defaultTabComponent: "studio",
      createTabComponent({ id }) {
        const Icon = id === "dogStatus" ? Dog : id === "armStatus" ? Wrench : undefined;
        if (!Icon) return;
        const tab = new DefaultTab();
        const element = document.createElement("span");
        element.className = "studio-status-icon";
        tab.element.prepend(element);
        tab.addDisposables(mount({ element, icon: <Icon size={13} aria-hidden="true"/> }));
        return tab;
      },
      createComponent({ id }) {
        const editor = editors.get(id);
        if (editor) return { element: editor, init() {} };
        const element = document.createElement("div");
        element.className = "studio-content";
        // Keep unapplied sequence fields and command text with this workspace.
        // Dockview can remove and reattach the editor without unmounting React.
        if (id === "sequence" || id === "repl") {
          editors.set(id, element);
          mount({ element, panel: id });
          return { element, init() {} };
        }
        const zoom = (expand: boolean) => {
          const panel = api.getPanel(id)?.api;
          if (expand) panel?.maximize();
          else panel?.exitMaximized();
        };
        const options: ViewOptions = {
          initial: views[id],
          save(value) {
            views[id] = value;
            scheduleSave();
          },
          watchVisibility(update) {
            const panel = api.getPanel(id)?.api;
            if (!panel) return;
            const sync = () => update(panel.isVisible, panel.isMaximized());
            sync();
            const listener = panel.onDidVisibilityChange(sync);
            return () => listener.dispose();
          },
        };
        return { ...mount({ element, panel: panelType(id), zoom, options }), init() {} };
      },
      createRightHeaderActionComponent(group) {
        const element = document.createElement("div");
        element.className = "studio-actions";
        return { ...mount({ element, group }), init() {} };
      },
    });

    const emitPanels = () => {
      if (disposed) return;
      const open = new Set<PanelId>();
      for (const panel of api.panels) {
        try { open.add(panelType(panel.id)); } catch { /* ignore unknown panel ids */ }
      }
      let activePanel: PanelId | undefined;
      const activeId = api.activePanel?.id;
      if (activeId) {
        try { activePanel = panelType(activeId); } catch { /* ignore unknown panel ids */ }
      }
      setPanelState(prev => {
        if (prev.activePanel === activePanel && prev.openPanels.size === open.size &&
            [...open].every(id => prev.openPanels.has(id))) {
          return prev;
        }
        return { openPanels: open, activePanel };
      });
    };
    const panelListeners = [
      api.onDidAddPanel(emitPanels),
      api.onDidRemovePanel(emitPanels),
      api.onDidActivePanelChange(emitPanels),
    ];

    dock.current = api;
    const closePanel = createClosePanelHandler(api);
    const children = new Map<Window, () => void>();
    api.onDidAddPopoutGroup(({ window: view, group }) => {
      applyTheme(view.document, activeTheme.current);
      const element = view.document.createElement("div");
      element.className = "studio-detached-bar";
      view.document.body.prepend(element);
      children.set(view, mount({ element }).dispose);
      void windows.bind(view, group.panels[0]?.id).catch(report);
    });
    api.onWillClosePopoutWindow(({ window: view }) => {
      children.get(view)?.();
      children.delete(view);
      windows.close(view);
    });
    api.onDidOpenPopoutWindowFail(event => report("Could not open a panel window (" + event.reason + ")"));

    let dropped = false;
    api.onDidDrop(() => { dropped = true; });
    api.onWillDragPanel(({ panel, nativeEvent }) => {
      dropped = false;
      const source = panel.group.element.ownerDocument;
      source.addEventListener("dragend", event => {
        if (dropped || nativeEvent.defaultPrevented) return;
        void windows.detach(api, panel, event).catch(report);
      }, { capture: true, once: true });
    });

    function snapshot(): WorkspaceLayout {
      const dock = api.toJSON();
      const popups = api.getPopouts();
      dock.popoutGroups?.forEach((group, i) => {
        group.position = windows.bounds(popups[i].window);
      });
      return readLayout(JSON.stringify({ schema: 1, preset: current, main: windows.bounds(window), dock, views }));
    }

    function persist() {
      if (busy || disposed) return;
      const json = JSON.stringify(snapshot());
      localStorage.setItem(layoutKey(current, screens), json);
      localStorage.setItem(latest, json);
    }

    function load(name: Preset, layout?: WorkspaceLayout, placeMain = false) {
      busy = true;
      current = name;
      views = { ...layout?.views };
      setPreset(current);
      setError("");
      try {
        if (layout) {
          const copy = adaptLayout(layout, windows.displays);
          if (placeMain) void windows.place(window, copy.main).catch(report);
          windows.restore(copy.dock);
          api.fromJSON(copy.dock);
        } else {
          applyPreset(api, current);
        }
      } catch (reason) {
        report(reason);
        applyPreset(api, current);
      }
      void api.popoutRestorationPromise.finally(() => {
        busy = false;
        emitPanels();
        scheduleSave();
      });
    }

    const actions: WorkspaceHandle = {
      saveLayout: snapshot,
      handleClosePanel(label) {
        return closePanel(windows.viewForLabel(label));
      },
      restoreLayout(layout) {
        const clean = readLayout(JSON.stringify(layout));
        persist();
        load(clean.preset, clean, true);
      },
      preset(name, reset = false) {
        persist();
        const saved = !reset && localStorage.getItem(layoutKey(name, screens));
        load(name, saved ? readLayout(saved) : undefined);
      },
      openPanel(id, duplicate = false) {
        const current = api.getPanel(id);
        if (current && !(duplicate && cameras.includes(id))) {
          current.api.setActive();
          current.group.element.ownerDocument.defaultView?.focus();
          return;
        }
        let key: string = id;
        for (let i = 2; api.getPanel(key); i++) key = id + "-" + i;
        api.addPanel(panelInfo(key));
      },
      dock(id) {
        const panel = api.getPanel(id);
        if (!panel) return;
        const view = panel.group.element.ownerDocument.defaultView;
        if (view && view !== window && api.panels.filter(item => item.group.element.ownerDocument === view.document).length === 1) {
          // Dockview returns the last tab to its recorded position on native close.
          view.dispatchEvent(new Event("beforeunload"));
          return;
        }
        const group = api.groups.find(item => item.api.location.type === "grid");
        panel.api.moveTo({ group: group ?? api.addGroup(), position: "center" });
      },
      async detach(id) {
        const panel = api.getPanel(id);
        if (panel) await windows.detach(api, panel);
      },
    };

    async function restoreScreens() {
      const displays = await workAreas();
      const key = JSON.stringify(displays);
      if (disposed || key === screens) return;
      const previous = screens ? snapshot() : null;
      windows.displays = displays;
      screens = key;
      const last = localStorage.getItem(latest);
      const fallback = previous ?? (last ? readLayout(last) : undefined);
      const preferred = !previous && playback ? initialPreset : fallback?.preset ?? current;
      const saved = localStorage.getItem(layoutKey(preferred, screens));
      const layout = saved ? readLayout(saved) : fallback;
      load(preferred, layout?.preset === preferred ? layout : undefined, true);
    }

    api.onDidLayoutChange(scheduleSave);
    window.addEventListener("focus", restoreScreens);
    // Save before Dockview closes its children in the same unload event.
    window.addEventListener("beforeunload", persist, true);
    void windows.bind(window).then(restoreScreens).catch(reason => {
      if (disposed) return;
      load(initialPreset);
      report(reason);
    }).then(async () => {
      if (playback) await api.popoutRestorationPromise;
      if (disposed) return;
      if (playback) actions.openPanel("timeline");
      setController(actions);
    });

    return () => {
      persist();
      disposed = true;
      window.clearTimeout(timer);
      window.removeEventListener("focus", restoreScreens);
      window.removeEventListener("beforeunload", persist, true);
      for (const listener of panelListeners) listener.dispose();
      dock.current = null;
      api.dispose();
      windows.close(window);
    };
  }, [initialPreset, playback]);

  return <div className="studio-workspace">
    <LayoutHost controller={controller} current={preset} report={setError} menu={viewMenu} onState={handleLayoutState}/>
    {error && <button type="button" className="workspace-error" onClick={() => setError("")}>{error}</button>}
    <div className="studio-grid" ref={container} />
    {slots.map(({ key, element, panel, group, zoom, options, icon }) => {
      let content = panel ? renderPanel(panel) : icon ?? detachedHeader;
      if (zoom) content = <PanelZoom.Provider value={zoom}>
        <CameraOptions.Provider value={options}>{content}</CameraOptions.Provider>
      </PanelZoom.Provider>;
      if (group) {
        const detached = group.api.location.type === "popout";
        const label = detached ? "Dock active tab" : "Detach active tab";
        content = <button type="button" title={label} aria-label={label} onClick={() => {
          const active = group.activePanel;
          if (!active) return;
          if (active.api.location.type === "popout") controller?.dock(active.id);
          else void controller?.detach(active.id).catch(error => setError(String(error)));
        }}>{detached ? <PanelTopOpen size={13}/> : <ArrowUpRight size={14}/>}</button>;
      }
      return createPortal(content, element, key);
    })}
  </div>;
});
