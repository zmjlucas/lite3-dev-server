import { useSession } from "../session";
import Deployment from "./Deployment";

export default function Diagnostics() {
  const { state, open } = useSession();
  return <div className="panel stack">
    <div className="grid2">
      <span>Studio SDK</span><span>{state.sdk}</span>
      <span>Lite3 Service</span><span>{state.service ?? "Unavailable"}</span>
      {state.connected && <>
        <span>Control protocol</span><span>{state.controlCompatible ? "Compatible" : "Mismatch"}</span>
        <span>Camera protocol</span><span>{state.cameraCompatible ? "Compatible" : "Mismatch"}</span>
      </>}
    </div>
    {state.connected && (!state.controlCompatible || !state.cameraCompatible) &&
      <button type="button" onClick={() => open("deployment")}>Inspect service for upgrade</button>}
    <Deployment diagnostics/>
  </div>;
}
