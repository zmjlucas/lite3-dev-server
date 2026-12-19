import { RefreshCw } from "lucide-react";
import { permissions, useSession } from "../session";
import { Age, fixed } from "./DogStatus";

export const joints = ["base", "shoulder", "elbow", "wrist", "hand"] as const;

export default function ArmStatus() {
  const { state, run } = useSession();
  const arm = state.status?.arm;
  const cached = arm?.cached_feedback;
  const operation = arm?.hardware_operation;
  const armState = cached ? cached.moving ? "moving" : "stationary" : "none";
  const armLabel = cached ? cached.moving ? "Moving" : "Stationary" : "No feedback";

  return <div className="panel stack status-panel">
    <div className="status-head">
      <span className="status-arm-state" data-state={armState}>{armLabel}</span>
      <Age sample={cached}/>
    </div>
    <div className="status-table-wrap">
      <table>
        <thead>
          <tr><th>Joint</th><th>Measured °</th><th>Target °</th></tr>
        </thead>
        <tbody>
          {joints.map(joint => (
            <tr key={joint}>
              <td className="status-joint">{joint}</td>
              <td className="mono">{fixed(cached?.position_deg?.[joint])}</td>
              <td className="mono">{fixed(operation?.target_position_deg?.[joint] ?? state.target?.[joint])}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
    {operation && (
      <div className="status-ops">
        <div className="status-op">
          <span className="status-op-name">Operation</span>
          <span className="badge mono">{operation.phase}</span>
          {operation.reason && <span className="status-op-reason">{operation.reason}</span>}
        </div>
      </div>
    )}
    {arm?.reason && <div className="status-callout warn">{arm.reason}</div>}
    <div className="status-action">
      <button
        type="button"
        disabled={!permissions(state).canSample}
        title="Read fresh joint angles while idle (opening the serial port can reset the arm controller)"
        onClick={() => void run("sample")}
      >
        <RefreshCw size={13} strokeWidth={1.9}/>Sample
      </button>
    </div>
  </div>;
}
