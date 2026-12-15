import { createContext, useContext } from "react";
import type { Profile, StudioState } from "./bridge/client";
import type { PanelId } from "./workspace/presets";

export const defaultProfile: Profile = { name: "default", host: "192.168.1.103", port: 8080, direct: false };
export const emptyState: StudioState = {
  profiles: [], profile: null, connected: false, controlling: false, status: null,
  sources: [], sdk: "—", service: null, recording: null, reviewing: false,
  busy: null, cameraCompatible: false, controlCompatible: false, target: {},
};

export type Session = {
  state: StudioState;
  profile: Profile;
  edit(profile: Profile): void;
  open(panel: PanelId): void;
  run(method: string, args?: Record<string, unknown>): Promise<any>;
  logs: string[];
  progress: string[];
};
export const SessionContext = createContext<Session | null>(null);
export const useSession = () => useContext(SessionContext)!;

export function permissions(state: StudioState) {
  const status = state.status;
  const latched = !!status?.estop;
  const recovering = status?.dog?.phase === "stopping" || status?.arm?.hardware_operation?.phase === "stopping";
  const live = state.connected && !state.reviewing;
  const available = live && state.controlCompatible && !!status;
  const idle = available && !status.lease_active && !state.controlling && status.dog?.phase === "disarmed"
    && !["preflight", "moving", "stopping"].includes(status.arm?.hardware_operation?.phase)
    && !["preflight", "stopping"].includes(status.arm?.elasticity_operation?.phase);
  const blocked = state.reviewing ? "Viewing a recording" : !live ? "Connect to a robot" :
    !available ? "Control unavailable" : latched ? "Emergency stop latched" :
    recovering ? "Stop in progress" : !state.controlling ? "Take control to send commands" :
    state.busy ? "In progress · " + state.busy : "";
  return {
    live, latched, recovering, idle, blocked,
    confirmQuit: Boolean(state.modified || state.recording || state.controlling),
    canEdit: !state.connected && !state.controlling && !state.busy && !state.reviewing,
    canAcquire: idle && !latched && !status.deployment_reserved && !state.busy && status.mode === "hardware",
    canReset: available && !status.lease_active && !recovering && !state.controlling &&
      !!status.safety_revision && (latched || status.dog?.phase === "error"),
    canSample: idle && !latched && !state.busy && !status.deployment_reserved,
  };
}

export function target(profile: Profile) {
  return profile.url || profile.host + ":" + profile.port;
}

export function sessionLabel(state: StudioState) {
  const { latched, recovering } = permissions(state);
  if (state.reviewing) return "Playback";
  if (!state.connected) return "Disconnected";
  if (latched) return "Stop latched";
  if (recovering) return "Recovering";
  if (state.busy === "take_control") return "Requesting control";
  if (state.controlling) return "Controlling";
  if (!state.controlCompatible) return "Control unavailable";
  return state.status ? "Viewing" : "Connected";
}
