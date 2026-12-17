import { RefreshCw } from "lucide-react";
import { permissions, useSession } from "../session";
import { Age, fixed } from "./DogStatus";

export const joints = ["base", "shoulder", "elbow", "wrist", "hand"] as const;

export default function ArmStatus() {
  const { state, run } = useSession();
  const arm = state.status?.arm;
  const cached = arm?.cached_feedback;
  const operation = arm?.hardware_operation;
  return <div className="panel stack status-panel">
    <div className="row status-summary">
      <strong>{cached ? cached.moving ? "Moving" : "Stationary" : "No feedback"}</strong>
      <Age sample={cached}/>
    </div>
    <table><thead><tr><th>Joint</th><th>Measured °</th><th>Target °</th></tr></thead>
      <tbody>{joints.map(joint => <tr key={joint}><td>{joint}</td>
        <td>{fixed(cached?.position_deg?.[joint])}</td>
        <td>{fixed(operation?.target_position_deg?.[joint] ?? state.target?.[joint])}</td>
      </tr>)}</tbody>
    </table>
    {operation && <span>Operation · {operation.phase} {operation.reason}</span>}
    {arm?.reason && <div className="warn">{arm.reason}</div>}
    <button type="button" disabled={!permissions(state).canSample} onClick={() => void run("sample")}>
      <RefreshCw size={14}/>Read fresh sample</button>
    <span className="muted">Requires idle control. Opening the serial port can reset the controller.</span>
  </div>;
}
