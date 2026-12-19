import { useState } from "react";
import { Volume2, VolumeX } from "lucide-react";
import { permissions, useSession } from "../session";

export default function SpeakerControl() {
  const { state, run } = useSession();
  const [result, setResult] = useState("");
  const { blocked } = permissions(state);
  async function submit(enabled?: boolean) {
    const method = enabled === undefined ? "speaker.query" : "speaker.set_enabled";
    const data = await run("execute", { method, args: { enabled } });
    if (data !== undefined) setResult(data?.enabled == null ? "Request sent" : data.enabled ? "Enabled" : "Disabled");
  }
  const badgeClass = result === "Enabled" ? "badge ok" : result === "Disabled" ? "badge" : "badge focus";
  return <div className="panel stack speaker-panel">
    <div className="panel-head">
      <h2>Speaker</h2>
      {result && <span className={badgeClass}>{result}</span>}
    </div>
    <fieldset aria-label="Speaker controls" className="segmented-actions speaker-actions" disabled={!!blocked}>
      <button type="button" onClick={() => void submit()}>Read status</button>
      <button type="button" onClick={() => void submit(true)}><Volume2 size={14}/>Enable</button>
      <button type="button" onClick={() => void submit(false)}><VolumeX size={14}/>Disable</button>
    </fieldset>
    <div className={blocked ? "panel-callout warn" : "speaker-readout mono"}>
      {blocked || result || "Ready"}
    </div>
  </div>;
}
