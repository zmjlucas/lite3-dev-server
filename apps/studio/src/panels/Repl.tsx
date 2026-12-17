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
  return <div className="panel stack">
    <form className="row" onSubmit={async event => {
      event.preventDefault();
      const result = await run("preview", { text });
      if (result) setReview({ text, result });
    }}>
      <Terminal size={16}/><input className="mono" style={{ flex: 1 }} aria-label="Command"
        placeholder="e-30, jog e-30, sync, save pose1" value={text} onChange={e => edit(e.target.value)}/>
      <button type="submit" disabled={!text.trim()}>Preview</button>
      <button type="button" className="primary" disabled={!preview || !!blocked}
        onClick={() => void execute()}><Play size={13}/>Execute</button>
    </form>
    <span className="muted">Use e-30 for a target offset. Use jog e-30 for a measured offset.</span>
    {preview && <div className="stack">
      <div className="row"><span className="mono">{preview.method}</span>
        <span className="badge">{preview.source}</span>
        {Object.entries(preview.source === "delta" ? preview.args : preview.target).map(([name, angle]) =>
          <span key={name}>{name} {angle.toFixed(3)}°</span>)}
        {preview.source === "delta" && <span className="muted">Lite3 Service reads the starting angle at execution.</span>}
      </div>
      {blocked && <span className="warn">{blocked}</span>}
    </div>}
    <ManualOptions/>
    <div className="row">{history.map((entry, index) =>
      <button type="submit" key={index} className="mono" onClick={() => edit(entry)}>{entry}</button>)}</div>
    {dialog}
  </div>;
}
