import { invoke } from "@tauri-apps/api/core";
import { call, type StudioState } from "./client";
import type { PanelId } from "../workspace/presets";

export const checkingInstall = "lite3InstallCheck" in window;

export async function checkInstall(state: StudioState, open: (panel?: PanelId) => void) {
  const idle = !state.connected && !state.controlling && !state.busy && !state.reviewing;
  const paint = () => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
  const selector = '.home-tool[data-tool="connection"] input';
  open("connection");
  await paint();
  const shown = Boolean(document.querySelector(selector)?.getClientRects().length);
  open();
  await paint();
  const panel = shown && !document.querySelector(selector) && !!document.querySelector(".connect-submit");
  await call("shutdown");
  await invoke("finish_check", { idle, panel });
}
