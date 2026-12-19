import { useSession } from "../session";
import Deployment from "./Deployment";

export default function Diagnostics() {
  const { state, open } = useSession();
  return <div className="panel stack diagnostics-panel">
    <div className="diag-matrix">
      <div className="diag-row">
        <span>Studio SDK</span>
        <span className="mono">{state.sdk}</span>
      </div>
      <div className="diag-row">
        <span>Lite3 Service</span>
        <span className="mono">{state.service ?? "Unavailable"}</span>
      </div>
      {state.connected && <>
        <div className="diag-row">
          <span>Control protocol</span>
          <span className={state.controlCompatible ? "badge ok" : "badge error"}>
            {state.controlCompatible ? "Compatible" : "Mismatch"}
          </span>
        </div>
        <div className="diag-row">
          <span>Camera protocol</span>
          <span className={state.cameraCompatible ? "badge ok" : "badge error"}>
            {state.cameraCompatible ? "Compatible" : "Mismatch"}
          </span>
        </div>
      </>}
    </div>
    {state.connected && (!state.controlCompatible || !state.cameraCompatible) &&
      <button type="button" className="primary diag-upgrade-btn" onClick={() => open("deployment")}>
        Inspect service for upgrade
      </button>}
    <div className="diag-divider"/>
    <Deployment diagnostics/>
  </div>;
}
