import { invoke } from "@tauri-apps/api/core";
import { flushSync } from "react-dom";
import { call, type StudioState } from "./client";
import type { PanelId } from "../workspace/presets";

export const checkingInstall = "lite3InstallCheck" in window;

export async function checkInstall(state: StudioState, open: (panel?: PanelId) => void) {
  const idle = !state.connected && !state.controlling && !state.busy && !state.reviewing;
  const selector = '.home-tool[data-tool="connection"] input';
  // A background webview can suspend animation frames. Commit each change
  // before checking the real panel layout, even on a locked desktop.
  flushSync(() => open("connection"));
  const shown = Boolean(document.querySelector(selector)?.getClientRects().length);
  flushSync(() => open());
  const panel = shown && !document.querySelector(selector) && !!document.querySelector(".connect-submit");
  await call("shutdown");
  await invoke("finish_check", { idle, panel });
}
