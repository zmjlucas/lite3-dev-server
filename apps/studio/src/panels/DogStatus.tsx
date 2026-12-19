import { useSession } from "../session";
import "./status.css";

export function fixed(value: unknown, precision = 2) {
  return typeof value === "number" && Number.isFinite(value) ? value.toFixed(precision) : "—";
}

export function Age({ sample }: { sample?: { age_s?: number; fresh?: boolean } }) {
  return <span className={`badge mono status-age${!sample?.fresh ? " warn" : ""}`}>
    {sample?.age_s == null ? "No sample" :
      `${sample.fresh ? "Age" : "Stale ·"} ${fixed(sample.age_s)} s`}
  </span>;
}

const operations = ["action", "posture_action", "crawl_action", "autonomous_action", "sequence"] as const;

export default function DogStatus() {
  const { state } = useSession();
  const dog = state.status?.dog;
  const feedback = dog?.feedback;
  const angles = feedback?.orientation_deg;
  const balance = feedback?.balanced;
  const activeOps = operations.flatMap(key => {
    const op = dog?.[key];
    return op ? [{ key, op }] : [];
  });

  return <div className="panel stack status-panel">
    <div className="status-head">
      <span className="status-eyebrow">State</span>
      <Age sample={feedback}/>
    </div>
    <div className="status-kpis">
      <div className="status-kpi">
        <span className="status-kpi-label">Posture</span>
        <strong>{feedback?.posture || "Unknown"}</strong>
      </div>
      <div className="status-kpi">
        <span className="status-kpi-label">Balance</span>
        <strong className={balance == null ? "status-neutral" : balance ? "status-dot ok" : "status-dot error"}>
          {balance == null ? "—" : balance ? "Stable" : "Lost"}
        </strong>
      </div>
      <div className="status-kpi">
        <span className="status-kpi-label">Motion</span>
        <strong>{dog?.phase || "—"}</strong>
      </div>
    </div>
    {feedback?.reason && <div className="status-callout warn">{feedback.reason}</div>}
    <div className="status-angles">
      {(["roll", "pitch", "yaw"] as const).map(axis => (
        <div key={axis} className="status-angle">
          <span className="status-angle-label">{axis}</span>
          <strong className="status-angle-value mono">
            {fixed(angles?.[axis], 1)}<span className="status-unit">°</span>
          </strong>
        </div>
      ))}
    </div>
    <div className="status-table-wrap">
      <table>
        <thead>
          <tr><th>Velocity</th><th>Measured</th><th>Command</th></tr>
        </thead>
        <tbody>
          {(["vx", "vy", "yaw"] as const).map(key => (
            <tr key={key}>
              <td>
                <span className="status-axis">{key}</span>{" "}
                <span className="status-unit">{key === "yaw" ? "rad/s" : "m/s"}</span>
              </td>
              <td className="mono">{fixed(feedback?.velocity_body?.[key])}</td>
              <td className="mono">{fixed(dog?.velocity?.[key])}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
    {activeOps.length > 0 && (
      <div className="status-ops">
        {activeOps.map(({ key, op }) => (
          <div key={key} className="status-op">
            <span className="status-op-name">{op.name ?? key.replace("_", " ")}</span>
            <span className="badge mono">{op.phase}</span>
            {op.reason && <span className="status-op-reason">{op.reason}</span>}
          </div>
        ))}
      </div>
    )}
    {dog?.error && <div className="status-callout error">{dog.error}</div>}
    {dog?.stop_reason_code && (
      <div className="status-callout warn">
        <span className="mono">{dog.stop_reason_code}</span> · Verify physical standstill.
      </div>
    )}
  </div>;
}
