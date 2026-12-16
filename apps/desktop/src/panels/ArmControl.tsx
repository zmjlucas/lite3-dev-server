import { useEffect, useState } from "react";
import { Bookmark, Minus, Plus, RefreshCw } from "lucide-react";
import { permissions, useSession } from "../session";
import { joints } from "./ArmStatus";
import { Age, fixed } from "./DogStatus";
import Dropdown from "../Dropdown";
import Range from "./Range";
import "./arm-control.css";

const limits = { base: 180, shoulder: 90, elbow: 90, wrist: 90, hand: 45 };
const labels = {
  step: "Step (°)", speed: "Speed (°/s)", acceleration: "Acceleration (°/s²)",
  tolerance: "Tolerance (°)", timeout: "Timeout (s)",
};

export default function ArmControl() {
  const { state, run } = useSession();
  const [preview, setPreview] = useState<Record<string, number>>({});
  const [cleared, setCleared] = useState<string>();
  const [settings, setSettings] = useState({ step: 2, speed: 20, acceleration: 45, tolerance: 5, timeout: 30 });
  const [quintic, setQuintic] = useState(false);
  const [live, setLive] = useState(false);
  const [pose, setPose] = useState("");
  const { blocked } = permissions(state);
  const arm = state.status?.arm;
  const feedback = arm?.cached_feedback;
  const disabled = !!blocked || !state.status?.capabilities?.arm;
  const { step, ...motion } = settings;

  useEffect(() => {
    setPreview({});
    setCleared(undefined);
    setLive(false);
  }, [state.connected, state.profile?.name, state.controlling, state.reviewing]);

  function adjust(joint: typeof joints[number], sign: number) {
    const value = preview[joint] ?? state.target[joint] ?? feedback?.position_deg?.[joint];
    if (live) {
      if (!disabled) void run("execute", { method: "arm.jog", args: { ...motion, [joint]: sign * step } });
    } else if (value != null) {
      setPreview({ ...preview, [joint]: Math.max(-limits[joint], Math.min(limits[joint], value + sign * step)) });
    }
  }

  return <div className="panel stack" onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget)) setLive(false);
  }}>
    <div className="row arm-heading">
      <h2>Arm targets</h2>
      <span className={live ? "jog-mode" : "preview-mode"}>{live ? "Live jog" : "Preview"}</span>
      <Age sample={feedback}/>
      <span className="muted">Step {step}°</span>
    </div>
    {(blocked || arm?.reason) && <span className="muted">{blocked || arm.reason}</span>}
    <div className="joint-list">
      <div className="joint-heading muted">
        <span>Joint</span><span>Read °</span><span>Target °</span><span>Step</span>
      </div>
      {joints.map(joint => {
        const measured = feedback?.position_deg?.[joint];
        const value = preview[joint] ?? state.target[joint] ?? measured;
        return <div key={joint} className="joint-row">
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
            return <button key={direction} className={live ? "danger" : ""}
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
    <div className="grid2 arm-actions">
      <button onClick={async () => { if ((await run("sync")) !== undefined) setPreview({}); }}
        disabled={!state.connected || state.reviewing}><RefreshCw size={14}/>Sync</button>
      <button className="primary" disabled={disabled || !Object.keys(preview).length} onClick={async () => {
        const result = await run("execute", { method: "arm.move_to", args: {
          ...preview, ...motion, interpolation: quintic ? "quintic" : undefined,
        } });
        if (result !== undefined) setPreview({});
      }}>Execute preview</button>
    </div>
    <label className={live ? "error" : ""}>
      <input type="checkbox" checked={live} disabled={disabled && !live} onChange={event => setLive(event.target.checked)}/>
      Live jog · each ± click moves one step
    </label>
    <div className="grid2">{Object.entries(labels).map(([key, label]) =>
      <label key={key}>{label}<input type="number" step="any" min={key === "tolerance" ? 0 : 0.01}
        value={settings[key as keyof typeof settings]}
        onChange={e => setSettings({ ...settings, [key]: Number(e.target.value) })}/></label>)}
      <label>Interpolation<Dropdown label="Interpolation" value={quintic ? "quintic" : "default"}
        onChange={value => setQuintic(value === "quintic")}
        options={[{ value: "default", label: "Default" }, { value: "quintic", label: "Quintic" }]}/></label>
    </div>
    <div className="row">
      <input placeholder="Pose name" aria-label="Pose name" value={pose} onChange={event => setPose(event.target.value)}/>
      <button disabled={!pose.trim()} onClick={() => void run("save_pose", { name: pose.trim() })}>
        <Bookmark size={14}/>Save pose</button>
    </div>
  </div>;
}
