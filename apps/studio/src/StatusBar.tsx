import { useEffect, useState } from "react";
import { CircleDot, Radio, TriangleAlert } from "lucide-react";
import { useSession } from "./session";

export default function StatusBar() {
  const { state, open } = useSession();
  const [metrics, setMetrics] = useState<{ fps: number; latency?: number }>();
  useEffect(() => {
    let timer = 0;
    function sample(event: Event) {
      setMetrics((event as CustomEvent).detail);
      window.clearTimeout(timer);
      timer = window.setTimeout(() => setMetrics(undefined), 2200);
    }
    window.addEventListener("studio-camera", sample);
    return () => {
      window.removeEventListener("studio-camera", sample);
      window.clearTimeout(timer);
    };
  }, []);
  const mismatch = state.connected && (!state.controlCompatible || !state.cameraCompatible);
  return <footer>
    <Radio size={14}/>
    <span>SDK {state.sdk}</span><span>Service {state.service || "—"}</span>
    {mismatch ? <button type="button" className="error" onClick={() => open("diagnostics")}>
      <TriangleAlert size={13}/>Protocol mismatch</button> :
      state.service && state.sdk !== state.service && <span className="warn">Versions differ</span>}
    <div style={{ flex: 1 }} />
    {state.connected && metrics && <span>{metrics.fps.toFixed(1)} fps · {metrics.latency?.toFixed(0) ?? "—"} ms</span>}
    <span>{state.busy || (state.reviewing ? "Recorded data" : "")}</span>
    {!state.reviewing &&
      <button type="button" data-panel="recording" onClick={() => open("recording")} className={state.recording ? "error" : ""}>
        <CircleDot size={13}/>{state.recording ? "Recording · " + state.recording : "Record"}
      </button>}
  </footer>;
}
