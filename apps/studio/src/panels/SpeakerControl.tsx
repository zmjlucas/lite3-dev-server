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
  return <div className="panel stack">
    <h2>Speaker</h2>
    <fieldset className="row" disabled={!!blocked}>
      <button type="button" onClick={() => void submit()}>Read status</button>
      <button type="button" onClick={() => void submit(true)}><Volume2 size={15}/>Enable</button>
      <button type="button" onClick={() => void submit(false)}><VolumeX size={15}/>Disable</button>
    </fieldset>
    <span className="muted">{blocked || result}</span>
  </div>;
}
