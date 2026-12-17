import { useState, useRef, useEffect, type ReactNode } from "react";
import { ChevronDown, CircleStop, Network, ShieldCheck, UserRound } from "lucide-react";
import { permissions, sessionLabel, target, useSession } from "./session";
import { useArmOptions } from "./arm/ArmSettings";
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

export default function TopBar({ detached = false }: { detached?: boolean }) {
  const { state, profile, open, run } = useSession();
  const [dialog, setDialog] = useState<"acquire" | "reset" | null>(null);
  const [pending, setPending] = useState(false);
  const [strict, setStrict] = useState(true);
  const { defaults: { tolerance } } = useArmOptions();
  useEffect(() => { if (!state.controlling) setPending(false); }, [state.controlling]);
  const active = state.profile ?? profile;
  const { canAcquire, canReset, latched, live, interrupted } = permissions(state);
  const owner = interrupted ? "Owner unavailable" :
    live && state.status?.lease_active ? state.status.owner || "Unknown owner" : "No owner";
  if (state.reviewing) return <header className={"topbar" + (detached ? " detached" : "")}>
    <strong>Playback</strong>
    <span className="muted playback-path">{state.reviewInfo?.path}</span>
    <button type="button" disabled={!!state.busy} onClick={() => void run("recording", { op: "close" })}>Close playback</button>
  </header>;
  return <header className={"topbar" + (detached ? " detached" : "")}>
    {!detached && <div className="brand"><img src={logo} width={26} height={26} alt=""/>Lite3 Studio</div>}
    <button type="button" className="profile" onClick={() => open("connection")} title={target(active)}>
      <Network size={15}/><strong>{active.name}</strong><span>{target(active)}</span><ChevronDown size={14}/>
    </button>
    <span className={"mode " + (latched || interrupted ? "error" : live ? "ok" : "")}>
      <i/>{sessionLabel(state)}
    </span>
    <span className="owner" title={"Client label · " + owner}><UserRound size={13}/>{owner}</span>
    <div style={{ flex: 1 }}/>
    <div className="row control-actions">
      {!detached && (state.controlling ?
        <><button type="button" onClick={() => void run("release")}>Stop and release</button>
          {pending || state.pendingArm ? <button type="button" onClick={async () => {
            if (await run("pending_result") !== undefined) setPending(false);
          }}>Check operation</button> :
            (state.busy === "execute" || state.busy === "command" || state.busy === "files") &&
              <button type="button" onClick={async () => {
                if (await run("cancel_wait") !== undefined) setPending(true);
              }}>Cancel waiting</button>}</> :
        canReset ? <button type="button" onClick={() => setDialog("reset")}>Reset stop</button> :
        <button type="button" className="primary" disabled={!canAcquire} onClick={() => setDialog("acquire")}>
          <ShieldCheck size={15}/>Take control</button>)}
      <button type="button" className="estop" title="Emergency stop" disabled={!live || latched} onClick={() => void run("estop")}>
        <CircleStop size={16}/>E-STOP
      </button>
    </div>
    {dialog === "acquire" && <Confirm title="Take control" accept="Take control" close={() => setDialog(null)}
      submit={() => { if (canAcquire) void run("take_control", { strict, tolerance }); }}>
      <b>{active.name} · {target(active)}</b>
      <span>Verify the robot and clear the work area. Posture stays unchanged.</span>
      <span className="muted">Service {state.service ?? "—"} · {state.sources.length} camera sources</span>
      <label><input type="checkbox" checked={strict} onChange={event => setStrict(event.target.checked)}/> Strict verification</label>
      <span>Arm tolerance · {tolerance}° from Settings</span>
    </Confirm>}
    {dialog === "reset" && <Confirm title="Reset stop" accept="Reset" close={() => setDialog(null)}
      submit={() => { if (canReset) void run("reset", { revision: state.status.safety_revision }); }}>
      <b>{target(active)}</b><span>Check physical standstill before reset. Control stays released.</span>
    </Confirm>}
  </header>;
}
