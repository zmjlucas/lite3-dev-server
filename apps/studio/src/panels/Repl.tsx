import { useState } from "react";
import { Play, Terminal } from "lucide-react";
import { useSession } from "../session";
import { ManualOptions } from "../arm/ArmSettings";
import { useArmCommand } from "../arm/ArmRecovery";
import type { ArmMethod } from "../arm/options";

type Preview = {
  method: ArmMethod | "save_pose" | "sync";
  args: Record<string, number>;
  target: Record<string, number>;
  source: string;
  blocked?: string;
};

export default function Repl() {
  const { run } = useSession();
  const { send, blocked: armBlocked, dialog } = useArmCommand();
  const [text, setText] = useState("");
  const [review, setReview] = useState<{ text: string; result: Preview }>();
  const [history, setHistory] = useState<string[]>([]);
  const preview = review && text === review.text ? review.result : undefined;
  const motion = preview?.method === "arm.move_to" || preview?.method === "arm.jog";
  const blocked = preview?.blocked || (motion ? armBlocked : "");
  function edit(value: string) {
    setText(value);
    setReview(undefined);
  }
  async function execute() {
    if (!preview || blocked) return;
    function sent() {
      setHistory(previous => [text, ...previous].slice(0, 40));
      edit("");
    }
    if (preview.method === "arm.move_to" || preview.method === "arm.jog") {
      await send(preview.method, preview.args, sent);
    } else if (await run("command", { text }) !== undefined) sent();
  }
  return <div className="panel stack repl-panel">
    <form className="repl-bar" onSubmit={async event => {
      event.preventDefault();
      const result = await run("preview", { text });
      if (result) setReview({ text, result });
    }}>
      <div className="repl-input-wrap">
        <Terminal size={14} className="repl-icon" aria-hidden="true"/>
        <input className="mono" aria-label="Command"
          placeholder="e-30, jog e-30, sync, save pose1" value={text} onChange={e => edit(e.target.value)}/>
      </div>
      <button type="submit" disabled={!text.trim()}>Preview</button>
      <button type="button" className="primary" disabled={!preview || !!blocked}
        onClick={() => void execute()}><Play size={13}/>Execute</button>
    </form>
    <span className="panel-note">Use e-30 for a target offset. Use jog e-30 for a measured offset.</span>
    {preview && <div className="panel-card stack repl-preview">
      <div className="repl-preview-head">
        <code className="repl-method">{preview.method}</code>
        <span className="badge focus">{preview.source}</span>
      </div>
      <div className="repl-chips">
        {Object.entries(preview.source === "delta" ? preview.args : preview.target).map(([name, angle]) =>
          <span key={name} className="badge mono">{name} {angle.toFixed(3)}°</span>)}
      </div>
      {preview.source === "delta" &&
        <span className="panel-note">Lite3 Service reads the starting angle at execution.</span>}
      {blocked && <span className="panel-callout warn">{blocked}</span>}
    </div>}
    <ManualOptions/>
    {history.length > 0 && <section className="panel-section">
      <h3 className="section-eyebrow">Recent commands</h3>
      <div className="repl-history">{history.map((entry, index) =>
        <button type="button" key={index} className="mono repl-history-chip" onClick={() => edit(entry)}>{entry}</button>)}</div>
    </section>}
    {dialog}
  </div>;
}
