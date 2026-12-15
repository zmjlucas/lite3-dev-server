import { useEffect, useState } from "react";
import { useSession } from "../session";
import { fixed } from "./DogStatus";

type Sample = { roll?: number; pitch?: number; yaw?: number; vx?: number; vy?: number };

export default function TelemetryPlots() {
  const { state } = useSession();
  const [samples, setSamples] = useState<Sample[]>([]);
  const feedback = state.status?.dog?.feedback;
  useEffect(() => {
    if (!state.connected && !state.reviewing) setSamples([]);
    else setSamples(old => [...old.slice(-119), !feedback?.fresh ? {} : {
      ...feedback.orientation_deg, vx: feedback.velocity_body?.vx, vy: feedback.velocity_body?.vy,
    }]);
  }, [feedback, state.connected, state.reviewing]);
  return <div className="panel stack">
    <span className="muted">{state.reviewing ? "Playback" : "Live"} · last 120 samples</span>
    {(["roll", "pitch", "yaw", "vx", "vy"] as const).map(axis => {
      const values = samples.map(point => point[axis]);
      const scale = Math.max(0.1, ...values.map(value => Math.abs(value ?? 0)));
      const path = values.map((value, index) => value == null ? "" :
        (values[index - 1] == null ? "M" : "L") + (index + 120 - values.length) + " " +
        (23 - value / scale * 20)).join(" ");
      return <div key={axis}>
        <div className="row"><strong>{axis}</strong><span className="muted">
          {fixed(values.at(-1))} {axis.startsWith("v") ? "m/s" : "°"}</span></div>
        <svg width="100%" height="46" viewBox="0 0 120 46" preserveAspectRatio="none" aria-label={axis}>
          <path d="M0 23 H120" stroke="var(--line)" />
          <path d={path} stroke="var(--accent)" vectorEffect="non-scaling-stroke" fill="none" strokeWidth="1.5"/>
        </svg>
      </div>;
    })}
  </div>;
}
