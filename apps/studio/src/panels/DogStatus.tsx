import { useSession } from "../session";
import "./status.css";

export function fixed(value: unknown, precision = 2) {
  return typeof value === "number" && Number.isFinite(value) ? value.toFixed(precision) : "—";
}

export function Age({ sample }: {sample?: { age_s?: number; fresh?: boolean }}) {
  return <span className={!sample?.fresh ? "warn" : "muted"}>{sample?.age_s == null ? "No sample" :
    (sample.fresh ? "Age " : "Stale · ") + fixed(sample.age_s) + " s"}</span>;
}

export default function DogStatus() {
  const { state } = useSession();
  const dog = state.status?.dog;
  const feedback = dog?.feedback;
  const angles = feedback?.orientation_deg;
  const balance = feedback?.balanced;
  return <div className="panel stack status-panel">
    <div className="row status-summary"><span>Posture</span><Age sample={feedback}/>
      <strong>{feedback?.posture || "Unknown"}</strong></div>
    <div className="row status-summary"><span>Balance</span>
      <strong className={balance == null ? "" : balance ? "ok" : "error"}>
        {balance == null ? "—" : balance ? "Stable" : "Lost"}
      </strong></div>
    <div className="row status-summary"><span>Motion</span><strong>{dog?.phase || "—"}</strong></div>
    {feedback?.reason && <span className="warn">{feedback.reason}</span>}
    <div className="status-angles">
      {["roll", "pitch", "yaw"].map(axis => <div key={axis}><span>{axis}</span>{fixed(angles?.[axis], 1)}°</div>)}
    </div>
    <table><thead><tr><th>Velocity</th><th>Measured</th><th>Command</th></tr></thead>
      <tbody>{["vx", "vy", "yaw"].map(key => <tr key={key}>
        <td>{key} ({key === "yaw" ? "rad/s" : "m/s"})</td>
        <td>{fixed(feedback?.velocity_body?.[key])}</td><td>{fixed(dog?.velocity?.[key])}</td>
      </tr>)}</tbody>
    </table>
    {["action", "posture_action", "crawl_action", "autonomous_action", "sequence"].map(key => {
      const op = dog?.[key];
      return op && <div key={key}>{op.name ?? key.replace("_", " ")} · {op.phase} {op.reason}</div>;
    })}
    {dog?.error && <span className="error">{dog.error}</span>}
    {dog?.stop_reason_code && <span className="warn">{dog.stop_reason_code} · Verify physical standstill.</span>}
  </div>;
}
