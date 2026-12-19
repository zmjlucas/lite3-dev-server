import { useEffect, useState } from "react";
import { useSession } from "../session";
import { fixed } from "./DogStatus";
import "./plots.css";

type Sample = { roll?: number; pitch?: number; yaw?: number; vx?: number; vy?: number };

const axes = ["roll", "pitch", "yaw", "vx", "vy"] as const;
const width = 120;
const height = 52;
const baseline = 26;
const amplitude = 21;

function formatScale(scale: number) {
  if (scale >= 10) return scale.toFixed(0);
  if (scale >= 1) return scale.toFixed(1);
  return scale.toFixed(2);
}

function buildSeries(values: (number | undefined)[], scale: number) {
  const offset = width - values.length;
  const lineParts: string[] = [];
  const areaParts: string[] = [];
  let segment: { x: number; y: number }[] = [];
  let lastPoint: { x: number; y: number } | undefined;

  function flushSegment() {
    if (segment.length === 0) return;
    lineParts.push(segment.map((pt, i) => `${i === 0 ? "M" : "L"}${pt.x} ${pt.y.toFixed(2)}`).join(" "));
    if (segment.length >= 2) {
      const start = segment[0].x;
      const end = segment[segment.length - 1].x;
      const curve = segment.map(pt => `L${pt.x} ${pt.y.toFixed(2)}`).join(" ");
      areaParts.push(`M${start} ${baseline} ${curve} L${end} ${baseline} Z`);
    }
    segment = [];
  }

  for (let index = 0; index < values.length; index++) {
    const value = values[index];
    if (value == null || !Number.isFinite(value)) {
      flushSegment();
      continue;
    }
    const point = { x: index + offset, y: baseline - (value / scale) * amplitude };
    segment.push(point);
    lastPoint = point;
  }
  flushSegment();

  return { linePath: lineParts.join(" "), areaPath: areaParts.join(" "), lastPoint };
}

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

  return <div className="panel stack plots-panel">
    <div className="plots-header">
      <span className="plots-mode" data-mode={state.reviewing ? "playback" : "live"}>
        {state.reviewing ? "PLAYBACK" : "LIVE"}
      </span>
      <span className="mono plots-window">120 samples</span>
    </div>
    {axes.map(axis => {
      const values = samples.map(point => point[axis]);
      const scale = Math.max(0.1, ...values.map(value => Math.abs(value ?? 0)));
      const scaleText = formatScale(scale);
      const { linePath, areaPath, lastPoint } = buildSeries(values, scale);
      const unit = axis.startsWith("v") ? "m/s" : "°";
      return <div key={axis} className="plot-card">
        <div className="plot-card-head">
          <span className="plot-axis">{axis}</span>
          <span className="plot-value mono">
            <strong>{fixed(values.at(-1))}</strong>
            <span className="plot-unit">{unit}</span>
          </span>
        </div>
        <div className="plot-chart">
          <svg width="100%" height={height} viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" aria-label={axis}>
            <line x1="0" y1={baseline} x2={width} y2={baseline} className="plot-baseline" vectorEffect="non-scaling-stroke"/>
            {areaPath && <path d={areaPath} className="plot-area"/>}
            {linePath && <path d={linePath} className="plot-stroke" vectorEffect="non-scaling-stroke"/>}
          </svg>
          <span className="plot-tick plot-tick-max mono" aria-hidden="true">+{scaleText}</span>
          <span className="plot-tick plot-tick-min mono" aria-hidden="true">−{scaleText}</span>
          {lastPoint && (
            <span
              className="plot-dot"
              aria-hidden="true"
              style={{ left: `${(lastPoint.x / width) * 100}%`, top: `${(lastPoint.y / height) * 100}%` }}
            />
          )}
        </div>
      </div>;
    })}
  </div>;
}
