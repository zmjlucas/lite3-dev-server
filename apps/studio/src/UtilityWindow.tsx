import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { isTauri } from "@tauri-apps/api/core";
import { getAllWindows, type Window as NativeWindow } from "@tauri-apps/api/window";
import { X } from "lucide-react";
import { applyTheme, type Theme } from "./theme";
import "./utility-window.css";

export type UtilityWindowKind = "connection" | "deployment" | "settings";

type UtilityWindowProps = {
  kind: UtilityWindowKind;
  title: string;
  width?: number;
  height?: number;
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
  target.head.innerHTML = "";
  const base = target.createElement("base");
  base.href = source.baseURI;
  target.head.append(base);
  const charset = target.createElement("meta");
  charset.setAttribute("charset", "UTF-8");
  target.head.append(charset);
  const scheme = target.createElement("meta");
  scheme.name = "color-scheme";
  scheme.content = "light dark";
  target.head.append(scheme);
  for (const node of source.querySelectorAll('link[rel="stylesheet"], style')) {
    if (node instanceof HTMLLinkElement) {
      const link = target.createElement("link");
      link.rel = "stylesheet";
      link.href = node.href;
      target.head.append(link);
    } else {
      target.head.append(node.cloneNode(true));
    }
  }
}

export default function UtilityWindow({
  kind,
  title,
  width = 520,
  height = 600,
  theme,
  focusSeq,
  onClose,
  children,
}: UtilityWindowProps) {
  const [mount, setMount] = useState<HTMLElement | null>(null);
  const [fallback, setFallback] = useState(false);
  const popupRef = useRef<Window | null>(null);
  const nativeRef = useRef<NativeWindow | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const themeRef = useRef(theme);
  themeRef.current = theme;

  useEffect(() => {
    const left = Math.max(40, Math.round(window.screenX + (window.outerWidth - width) / 2));
    const top = Math.max(40, Math.round(window.screenY + (window.outerHeight - height) / 2));
    const url = `/popout.html?kind=utility&title=${encodeURIComponent(title)}`;
    const features = `popup=yes,width=${width},height=${height},left=${left},top=${top},resizable=yes`;
    const opened = window.open(url, `lite3-utility-${kind}`, features);
    if (!opened) {
      setFallback(true);
      return;
    }
    const child: Window = opened;
    popupRef.current = child;
    let closed = false;
    let unlistenNative: (() => void) | undefined;
    let boundLabel: string | undefined;

    function finishClose() {
      if (closed) return;
      closed = true;
      if (boundLabel) activeUtilityWindows.delete(boundLabel);
      unlistenNative?.();
      unlistenNative = undefined;
      if (nativeRef.current) {
        const handle = nativeRef.current;
        nativeRef.current = null;
        void handle.destroy().catch(() => {});
      } else if (!child.closed) {
        child.close();
      }
      popupRef.current = null;
      setMount(null);
      onCloseRef.current();
    }

    function initDocument() {
      if (closed || child.closed) return;
      const doc = child.document;
      doc.title = title;
      mirrorStyles(document, doc);
      applyTheme(doc, themeRef.current);
      doc.body.className = "utility-window-body";
      doc.body.innerHTML = "";
      const root = doc.createElement("div");
      root.className = "utility-window-root";
      doc.body.append(root);
      setMount(root);
      child.focus();
    }

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !child.document.querySelector("dialog[open]")) {
        const target = event.target as HTMLElement | null;
        if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA")) return;
        event.preventDefault();
        finishClose();
      }
    };
    const onUnload = () => finishClose();
    child.addEventListener("beforeunload", onUnload);
    child.addEventListener("unload", onUnload);
    child.addEventListener("keydown", onKeyDown);

    // Wait briefly if the popup is still navigating, otherwise mount immediately.
    let readyTimer = 0;
    const tryMount = () => {
      if (closed || child.closed) return;
      try {
        if (child.document?.body) {
          initDocument();
          return;
        }
      } catch {
        // Retry until same-origin popout document is ready.
      }
      readyTimer = window.setTimeout(tryMount, 30);
    };
    tryMount();

    if (isTauri()) {
      void (async () => {
        for (let attempt = 0; attempt < 20 && !closed; attempt++) {
          const windows = await getAllWindows();
          const label = (child as Window & { studioWindowLabel?: string }).studioWindowLabel;
          const handle =
            (label && windows.find(item => item.label === label)) ||
            windows
              .filter(item => item.label.startsWith("utility-") && !activeUtilityWindows.has(item.label))
              .sort((a, b) => Number(b.label.slice(8)) - Number(a.label.slice(8)))[0];
          if (handle) {
            nativeRef.current = handle;
            boundLabel = handle.label;
            activeUtilityWindows.set(boundLabel, finishClose);
            unlistenNative = await handle.onCloseRequested(event => {
              event.preventDefault();
              finishClose();
            });
            return;
          }
          await new Promise(resolve => window.setTimeout(resolve, 40));
        }
      })().catch(console.error);
    }

    return () => {
      window.clearTimeout(readyTimer);
      child.removeEventListener("beforeunload", onUnload);
      child.removeEventListener("unload", onUnload);
      child.removeEventListener("keydown", onKeyDown);
      if (!closed) {
        closed = true;
        if (boundLabel) activeUtilityWindows.delete(boundLabel);
        unlistenNative?.();
        if (nativeRef.current) {
          const handle = nativeRef.current;
          nativeRef.current = null;
          void handle.destroy().catch(() => {});
        } else if (!child.closed) {
          child.close();
        }
      }
    };
  }, [kind, title, width, height]);

  useLayoutEffect(() => {
    const child = popupRef.current;
    if (child && !child.closed) {
      applyTheme(child.document, theme);
    }
  }, [theme]);

  useEffect(() => {
    if (focusSeq <= 0) return;
    if (nativeRef.current) {
      void nativeRef.current.setFocus().catch(() => {});
    } else {
      popupRef.current?.focus();
    }
  }, [focusSeq]);

  if (fallback) {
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
