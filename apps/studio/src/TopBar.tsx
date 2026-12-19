import { useState, useRef, useEffect, type ReactNode } from "react";
import { CircleStop, Network, ShieldCheck, UserRound } from "lucide-react";
import { permissions, sessionLabel, target, useSession } from "./session";
import { useArmOptions } from "./arm/ArmSettings";
import { PresetControls } from "./workspace/LayoutBar";
import type { WorkspaceSummary } from "./workspace/Workspace";
import logo from "../src-tauri/icons/studio.svg";

export function Confirm({ children, title, accept, close, submit, disabled }: {
  children: ReactNode; title: string; accept: string; close(): void; submit(): void; disabled?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    ref.current?.showModal();
    cancel.current?.focus();
  }, []);
  return <dialog ref={ref} onCancel={close} aria-label={title}>
    <form className="stack" onSubmit={event => { event.preventDefault(); close(); submit(); }}>
      <h2>{title}</h2>{children}
      <div className="row end">
        <button type="button" ref={cancel} onClick={close}>Cancel</button>
        <button className="primary" type="submit" disabled={disabled}>{accept}</button>
      </div>
    </form>
  </dialog>;
}

export default function TopBar({ workspace }: { workspace?: WorkspaceSummary }) {
  const { state, profile, open, run } = useSession();
  const [dialog, setDialog] = useState<"acquire" | "reset" | null>(null);
  const [pending, setPending] = useState(false);
  const [strict, setStrict] = useState(true);
  const { defaults: { tolerance } } = useArmOptions();
  useEffect(() => { if (!state.controlling) setPending(false); }, [state.controlling]);
  const active = state.profile ?? profile;
  const { canAcquire, canReset, latched, live, interrupted } = permissions(state);
  const owner = interrupted ? "Unavailable" :
    live && state.status?.lease_active ? state.status.owner || "Unknown" : "No owner";
  const ambient = state.reviewing
    ? "neutral"
    : latched || interrupted
      ? "danger"
      : state.controlling && live
        ? "lease"
        : "neutral";
  const modeClass = latched || interrupted ? "error" : state.controlling && live ? "lease" : live ? "ok" : "";
  const modeLabel = sessionLabel(state);

  if (state.reviewing) {
    return <header className="topbar" data-ambient="neutral">
      <div className="topbar-left">
        <span className="mode playback mono"><i/>Playback</span>
        <span className="muted mono playback-path" title={state.reviewInfo?.path}>{state.reviewInfo?.path}</span>
      </div>
      <PresetControls summary={workspace}/>
      <div className="topbar-right">
        <button type="button" disabled={!!state.busy} onClick={() => void run("recording", { op: "close" })}>Close playback</button>
      </div>
    </header>;
  }

  return <header className="topbar" data-ambient={ambient}>
    <div className="topbar-left">
      <div className="brand">
        <img src={logo} width={20} height={20} alt=""/>
        <span className="brand-wordmark">Lite3 Studio</span>
      </div>
      <button type="button" className="profile" onClick={() => open("connection")} title={`Connection settings (${target(active)})`}>
        <Network size={14}/><strong>{active.name}</strong><span className="mono">{target(active)}</span>
      </button>
    </div>
    <PresetControls summary={workspace}/>
    <div className="topbar-right">
      <span className={"mode " + modeClass} title={modeLabel + " · " + owner}>
        <i/>{modeLabel}
      </span>
      <span className="owner" title={"Lease owner: " + owner}><UserRound size={12}/>{owner}</span>
      <div className="row control-actions">
        {state.controlling ?
          <><button type="button" onClick={() => void run("release")}>Release</button>
            {pending || state.pendingArm ? <button type="button" onClick={async () => {
              if (await run("pending_result") !== undefined) setPending(false);
            }}>Check status</button> :
              (state.busy === "execute" || state.busy === "command" || state.busy === "files") &&
                <button type="button" onClick={async () => {
                  if (await run("cancel_wait") !== undefined) setPending(true);
                }}>Stop waiting</button>}</> :
          canReset ? <button type="button" onClick={() => setDialog("reset")}>Reset stop</button> :
          <button type="button" className="primary" disabled={!canAcquire} onClick={() => setDialog("acquire")}>
            <ShieldCheck size={14}/>Take control</button>}
        <button type="button" className="estop" title="Emergency stop" disabled={!live || latched} onClick={() => void run("estop")}>
          <CircleStop size={15}/>E-STOP
        </button>
      </div>
    </div>
    {dialog === "acquire" && <Confirm title="Take control" accept="Take control" close={() => setDialog(null)}
      submit={() => { if (canAcquire) void run("take_control", { strict, tolerance }); }}>
      <b>{active.name} · {target(active)}</b>
      <span>Clear the area around the robot before taking control.</span>
      <span className="muted">Service {state.service ?? "—"} · {state.sources.length} cameras · Arm tolerance {tolerance}°</span>
      <label title="Stop a command or sequence immediately if a check fails">
        <input type="checkbox" checked={strict} onChange={event => setStrict(event.target.checked)}/> Strict checks
      </label>
    </Confirm>}
    {dialog === "reset" && <Confirm title="Reset emergency stop" accept="Reset" close={() => setDialog(null)}
      submit={() => { if (canReset) void run("reset", { revision: state.status.safety_revision }); }}>
      <b>{target(active)}</b>
      <span>Make sure the robot has stopped before resetting. Control stays released.</span>
    </Confirm>}
  </header>;
}
