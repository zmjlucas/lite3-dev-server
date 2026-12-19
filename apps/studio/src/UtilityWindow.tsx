import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { isTauri } from "@tauri-apps/api/core";
import { getAllWindows, type Window as NativeWindow } from "@tauri-apps/api/window";
import { X } from "lucide-react";
import { applyTheme, type Theme } from "./theme";
import "./utility-window.css";

export type UtilityWindowKind = "connection" | "deployment" | "settings";

export type UtilityPopupHandle = {
  popup: Window;
  ready: Promise<HTMLElement | null>;
  onClosed(cb: () => void): () => void;
  close(): void;
  focus(): void;
  bindNative(handle: NativeWindow): void;
};

type UtilityWindowProps = {
  title: string;
  handle: UtilityPopupHandle | null;
  theme: Theme;
  focusSeq: number;
  onClose(): void;
  children: ReactNode;
};

const activeUtilityWindows = new Map<string, () => void>();

export function closeUtilityWindowByLabel(label: string): boolean {
  const close = activeUtilityWindows.get(label);
  if (!close) return false;
  close();
  return true;
}

function mirrorStyles(source: Document, target: Document) {
  for (const sheet of Array.from(source.styleSheets)) {
    try {
      const rules = Array.from(sheet.cssRules)
        .map(rule => rule.cssText)
        .join("\n");
      const style = target.createElement("style");
      style.textContent = rules;
      target.head.appendChild(style);
    } catch {
      if (sheet.href) {
        const link = target.createElement("link");
        link.rel = "stylesheet";
        link.href = sheet.href;
        target.head.appendChild(link);
      }
    }
  }
}

/**
 * Must be called synchronously inside a user-gesture handler (onClick / onKeyDown)
 * so macOS WKWebView permits window.open() and attaches the load listener before
 * /popout.html finishes loading.
 */
export function openUtilityPopup(
  kind: UtilityWindowKind,
  title: string,
  width: number,
  height: number,
  theme: Theme,
): UtilityPopupHandle | null {
  const url = `/popout.html?kind=utility&role=${encodeURIComponent(kind)}&title=${encodeURIComponent(title)}&w=${width}&h=${height}`;
  // Position is deduced natively in Rust from the main window & monitor work area;
  // omit top/left here so macOS WKWebView does not override placement with stale screenX/screenY.
  const features = isTauri()
    ? `width=${width},height=${height}`
    : `top=${Math.max(40, Math.round(window.screenY + (window.outerHeight - height) / 2))},left=${Math.max(40, Math.round(window.screenX + (window.outerWidth - width) / 2))},width=${width},height=${height}`;
  const opened = window.open(url, `lite3-utility-${kind}`, features);
  if (!opened) return null;

  const popup: Window = opened;
  let closed = false;
  let mounted = false;
  let nativeHandle: NativeWindow | null = null;
  let boundLabel: string | undefined;
  let unlistenNative: (() => void) | undefined;
  const closeListeners = new Set<() => void>();

  let resolveReady!: (el: HTMLElement | null) => void;
  const ready = new Promise<HTMLElement | null>(resolve => {
    resolveReady = resolve;
  });

  function finishClose() {
    if (closed) return;
    closed = true;
    window.clearInterval(closedPoll);
    window.removeEventListener("beforeunload", onParentUnload);
    if (boundLabel) activeUtilityWindows.delete(boundLabel);
    unlistenNative?.();
    unlistenNative = undefined;
    try {
      popup.removeEventListener("load", onLoad);
      popup.removeEventListener("beforeunload", onBeforeUnload);
      popup.removeEventListener("keydown", onKeyDown);
    } catch {
      // Ignore if already torn down.
    }
    if (nativeHandle) {
      const h = nativeHandle;
      nativeHandle = null;
      void h.destroy().catch(() => {});
    } else if (!popup.closed) {
      popup.close();
    }
    resolveReady(null);
    for (const cb of closeListeners) cb();
    closeListeners.clear();
  }

  const onBeforeUnload = () => finishClose();
  const onParentUnload = () => finishClose();
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === "Escape" && !popup.document.querySelector("dialog[open]")) {
      const target = event.target as HTMLElement | null;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA")) return;
      event.preventDefault();
      finishClose();
    }
  };

  function onLoad() {
    if (closed || mounted || popup.closed) return;
    mounted = true;
    try {
      const doc = popup.document;
      doc.title = title;
      mirrorStyles(document, doc);
      applyTheme(doc, theme);
      doc.body.className = "utility-window-body";
      doc.body.innerHTML = "";
      const root = doc.createElement("div");
      root.className = "utility-window-root";
      doc.body.appendChild(root);
      popup.addEventListener("beforeunload", onBeforeUnload);
      popup.addEventListener("keydown", onKeyDown);
      resolveReady(root);
      popup.focus();
    } catch {
      finishClose();
    }
  }

  window.addEventListener("beforeunload", onParentUnload);
  const closedPoll = window.setInterval(() => {
    if (popup.closed) finishClose();
  }, 250);

  popup.addEventListener("load", onLoad, { once: true });
  try {
    if (popup.document?.readyState === "complete" && popup.location?.pathname === "/popout.html") {
      onLoad();
    }
  } catch {
    // Wait for load event.
  }

  return {
    popup,
    ready,
    onClosed(cb) {
      if (closed) {
        cb();
        return () => {};
      }
      closeListeners.add(cb);
      return () => closeListeners.delete(cb);
    },
    close: finishClose,
    focus() {
      if (nativeHandle) {
        void nativeHandle.setFocus().catch(() => {});
      } else if (!popup.closed) {
        popup.focus();
      }
    },
    bindNative(handle) {
      if (closed) return;
      nativeHandle = handle;
      boundLabel = handle.label;
      activeUtilityWindows.set(boundLabel, finishClose);
      void handle
        .onCloseRequested(event => {
          event.preventDefault();
          finishClose();
        })
        .then(unlisten => {
          if (closed) unlisten();
          else unlistenNative = unlisten;
        })
        .catch(console.error);
    },
  };
}

export default function UtilityWindow({
  title,
  handle,
  theme,
  focusSeq,
  onClose,
  children,
}: UtilityWindowProps) {
  const [mount, setMount] = useState<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!handle) return;
    let active = true;
    const stopClosed = handle.onClosed(() => {
      if (active) {
        setMount(null);
        onCloseRef.current();
      }
    });
    void handle.ready.then(el => {
      if (active && el) setMount(el);
    });

    if (isTauri()) {
      void (async () => {
        for (let attempt = 0; attempt < 30 && active; attempt++) {
          const windows = await getAllWindows();
          const label = (handle.popup as Window & { studioWindowLabel?: string }).studioWindowLabel;
          const nativeWin =
            (label && windows.find(item => item.label === label)) ||
            windows
              .filter(item => item.label.startsWith("utility-") && !activeUtilityWindows.has(item.label))
              .sort((a, b) => Number(b.label.slice(8)) - Number(a.label.slice(8)))[0];
          if (nativeWin) {
            handle.bindNative(nativeWin);
            return;
          }
          await new Promise(resolve => window.setTimeout(resolve, 40));
        }
      })().catch(console.error);
    }

    return () => {
      active = false;
      stopClosed();
    };
  }, [handle]);

  useLayoutEffect(() => {
    if (handle && !handle.popup.closed) {
      try {
        applyTheme(handle.popup.document, theme);
      } catch {
        // Ignore while navigating.
      }
    }
  }, [handle, theme]);

  useEffect(() => {
    if (focusSeq > 0) handle?.focus();
  }, [handle, focusSeq]);

  if (!handle) {
    return (
      <dialog open className="utility-fallback" aria-label={title}>
        <header className="utility-fallback-header">
          <h2>{title}</h2>
          <button type="button" aria-label={`Close ${title}`} onClick={onClose}>
            <X size={15} />
          </button>
        </header>
        <div className="utility-fallback-body">{children}</div>
      </dialog>
    );
  }

  return mount ? createPortal(children, mount) : null;
}
