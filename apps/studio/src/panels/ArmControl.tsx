import { useEffect, useState } from "react";
import { Bookmark, Minus, Plus, RefreshCw } from "lucide-react";
import { permissions, useSession } from "../session";
import { joints } from "./ArmStatus";
import { Age, fixed } from "./DogStatus";
import { ManualOptions, useArmOptions } from "../arm/ArmSettings";
import { ArmHistory, useArmCommand } from "../arm/ArmRecovery";
import Range from "./Range";
import "./arm-control.css";

const limits = { base: 180, shoulder: 90, elbow: 90, wrist: 90, hand: 45 };

export default function ArmControl() {
  const { state, run } = useSession();
  const [preview, setPreview] = useState<Record<string, number>>({});
  const [cleared, setCleared] = useState<string>();
  const { effective: { step } } = useArmOptions();
  const { blocked, send, dialog } = useArmCommand();
  const [live, setLive] = useState(false);
  const [pose, setPose] = useState("");
  const { canSample } = permissions(state);
  const arm = state.status?.arm;
  const feedback = arm?.cached_feedback;
  const disabled = !!blocked;
  const edited = Object.keys(preview);
  const positions = feedback?.position_deg ?? {};

  useEffect(() => {
    if (!state.controlling) setPreview({});
    setCleared(undefined);
    setLive(false);
  }, [state.connected, state.profile?.name, state.controlling, state.reviewing]);

  function adjust(joint: typeof joints[number], sign: number) {
    const value = preview[joint] ?? positions[joint];
    if (live) {
      if (!disabled) void send("arm.jog", { [joint]: sign * step });
    } else if (value != null) {
      setPreview({ ...preview, [joint]: Math.max(-limits[joint], Math.min(limits[joint], value + sign * step)) });
    }
  }

  return <fieldset className="panel stack arm-control" aria-label="Arm controls" onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget)) setLive(false);
  }}>
    <div className="row arm-heading">
      <h2>Arm targets</h2>
      <span className={live ? "jog-mode" : "preview-mode"}>{live ? "Live jog" : "Preview"}</span>
      <Age sample={feedback}/>
      <span className="muted">Step {step}°</span>
    </div>
    <div className="stack arm-readiness">
      <div className="row">
        <strong>{state.controlling ? "You have control" : "Viewing"}</strong>
        {!state.controlling && state.status?.owner && <span>Owner · {state.status.owner}</span>}
      </div>
      <ArmHistory/>
      <div className="row">
        {arm?.reconnect_required ?
          <button type="button" disabled={!canSample} onClick={() => void run("reconnect_arm")}>Reconnect arm</button> :
          <button type="button" disabled={!canSample} onClick={() => void run("sample")}>Read fresh sample</button>}
        <button type="button" onClick={async () => { if ((await run("sync")) !== undefined) setPreview({}); }}
          disabled={!state.connected || state.reviewing || !!state.busy || !feedback?.fresh}>
          <RefreshCw size={14}/>Sync</button>
      </div>
      <span className="muted">{feedback?.fresh ? "Sync copies readings for poses and offsets and clears edits." :
        "Sync needs fresh readings. Each move requests its own reading."}
        {state.controlling ? " Stop and release to sample manually." : " Sampling requires idle control and can reset the controller."}</span>
      {feedback && !feedback.fresh && <span className="warn">Preview adjustments use the last reading. Live jog uses a new reading.</span>}
    </div>
    <ManualOptions/>
    <div className="joint-list">
      <div className="joint-heading muted">
        <span>Joint</span><span>Read °</span><span>Target °</span><span>Step</span>
      </div>
      {joints.map(joint => {
        const measured = positions[joint];
        const value = preview[joint] ?? positions[joint];
        return <div key={joint} className={"joint-row" + (joint in preview ? " edited" : "")}>
          <label htmlFor={"target-" + joint}>{joint}</label>
          <span className="joint-read">{fixed(measured, 1)}</span>
          <input id={"target-" + joint} type="number" step="any" min={-limits[joint]} max={limits[joint]}
            aria-label={joint + " target in degrees"} placeholder="Unset" value={cleared === joint ? "" : value ?? ""}
            onBlur={() => setCleared(undefined)} onChange={event => {
              const next = { ...preview };
              setCleared(event.target.value === "" ? joint : undefined);
              if (event.target.value === "") delete next[joint];
              else next[joint] = Number(event.target.value);
              setPreview(next);
            }}/>
          <div className="joint-steps">{[-1, 1].map(direction => {
            const Icon = direction < 0 ? Minus : Plus;
            return <button type="button" key={direction} className={live ? "danger" : ""}
              title={(live ? "Jog " : "Adjust preview · ") + joint + " " + direction * step + "°"}
              disabled={live ? disabled : value == null}
              onKeyDown={event => { if (event.repeat) event.preventDefault(); }}
              onClick={() => adjust(joint, direction)}><Icon size={15}/></button>;
          })}</div>
          <Range label={joint + " preview"} min={-limits[joint]} max={limits[joint]} step={0.1}
            value={value} onChange={angle => setPreview({ ...preview, [joint]: angle })}/>
        </div>;
      })}
    </div>
    <div className="row">
      <input placeholder="Pose name" aria-label="Pose name" value={pose} onChange={event => setPose(event.target.value)}/>
      <button type="button" disabled={!pose.trim()} onClick={() => void run("save_pose", { name: pose.trim() })}>
        <Bookmark size={14}/>Save pose</button>
    </div>
    <div className="arm-submit stack">
      <label className={live ? "error" : ""}>
        <input type="checkbox" checked={live} disabled={disabled && !live} onChange={event => setLive(event.target.checked)}/>
        Live jog · each ± click moves one step
      </label>
      <div className="row arm-actions">
        <span className={blocked ? "warn" : "muted"}>
          {blocked || (edited.length ? "Send " + edited.join(", ") : "Edit a joint to enable preview.")}
        </span>
        <button type="button" className="primary" disabled={disabled || !edited.length}
          onClick={() => void send("arm.move_to", preview, () => setPreview({}))}>Execute preview</button>
      </div>
    </div>
    {dialog}
  </fieldset>;
}
