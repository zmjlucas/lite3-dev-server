import { useState } from "react";
import { Play, Terminal } from "lucide-react";
import { permissions, useSession } from "../session";

type Preview = { method: string; target: Record<string, number>; source: string; blocked?: string };

export default function Repl() {
  const { state, run } = useSession();
  const [text, setText] = useState("");
  const [review, setReview] = useState<{ text: string; result: Preview }>();
  const [history, setHistory] = useState<string[]>([]);
  const preview = review && text === review.text ? review.result : undefined;
  const blocked = preview?.blocked || (["save_pose", "sync"].includes(preview?.method ?? "") ?
    "" : permissions(state).blocked);
  function edit(value: string) {
    setText(value);
    setReview(undefined);
  }
  async function execute() {
    if (!preview || blocked) return;
    setReview(undefined);
    const result = await run("command", { text });
    if (result !== undefined) {
      setHistory(previous => [text, ...previous].slice(0, 40));
      edit("");
    }
  }
  return <div className="panel stack">
    <form className="row" onSubmit={async event => {
      event.preventDefault();
      const result = await run("preview", { text });
      if (result) setReview({ text, result });
    }}>
      <Terminal size={16}/><input className="mono" style={{ flex: 1 }} aria-label="Command"
        placeholder="e-30, jog e-30, sync, save pose1" value={text} onChange={e => edit(e.target.value)}/>
      <button disabled={!text.trim()}>Preview</button>
      <button type="button" className="primary" disabled={!preview || !!blocked}
        onClick={() => void execute()}><Play size={13}/>Execute</button>
    </form>
    <span className="muted">Use e-30 for a target offset. Use jog e-30 for a measured offset.</span>
    {preview && <div className="stack">
      <div className="row"><span className="mono">{preview.method}</span>
        <span className="badge">{preview.source}</span>
        {Object.entries(preview.target).map(([name, angle]) => <span key={name}>{name} {angle.toFixed(3)}°</span>)}
      </div>
      {blocked && <span className="warn">{blocked}</span>}
    </div>}
    <div className="row">{history.map((entry, index) =>
      <button key={index} className="mono" onClick={() => edit(entry)}>{entry}</button>)}</div>
  </div>;
}
