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
    <span className="status-group">
      <Radio size={13} className={state.connected ? "ok" : ""}/>
      <span className="mono">SDK {state.sdk}</span>
      <span className="status-sep" aria-hidden="true">·</span>
      <span className="mono">Service {state.service || "—"}</span>
      {mismatch ? <button type="button" className="status-badge error" onClick={() => open("diagnostics")}>
        <TriangleAlert size={12}/>Protocol mismatch</button> :
        state.service && state.sdk !== state.service && <span className="badge warn status-badge">Versions differ</span>}
    </span>
    <div style={{ flex: 1 }} />
    <span className="status-group">
      {state.connected && metrics && <span className="mono">{metrics.fps.toFixed(1)} fps · {metrics.latency?.toFixed(0) ?? "—"} ms</span>}
      {(state.busy || state.reviewing) && <span className="badge status-badge status-busy">
        {state.busy && <i className="status-spinner" aria-hidden="true"/>}
        {state.busy || "Recorded data"}
      </span>}
      {!state.reviewing &&
        <button type="button" data-panel="recording" onClick={() => open("recording")} className={state.recording ? "record-btn active" : "record-btn"}>
          {state.recording
            ? <><i className="rec-dot" aria-hidden="true"/>REC · {state.recording}</>
            : <><CircleDot size={12}/>Record</>}
        </button>}
    </span>
  </footer>;
}
