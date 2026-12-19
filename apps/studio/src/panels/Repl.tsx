import { useState } from "react";
import { HelpCircle, Play, Terminal } from "lucide-react";
import { call } from "../bridge/client";
import { useSession } from "../session";
import { ManualOptions } from "../arm/ArmSettings";
import { useArmCommand } from "../arm/ArmRecovery";
import type { ArmMethod } from "../arm/options";

type ParsedCommand = {
  method: ArmMethod | "save_pose" | "sync";
  args: Record<string, number>;
  blocked?: string;
};

export default function Repl() {
  const { run } = useSession();
  const { send, blocked: armBlocked, dialog } = useArmCommand();
  const [text, setText] = useState("");
  const [running, setRunning] = useState(false);
  const [notice, setNotice] = useState("");
  const [history, setHistory] = useState<string[]>([]);

  async function execute(commandText: string) {
    const trimmed = commandText.trim();
    if (!trimmed || running) return;
    setNotice("");
    setRunning(true);
    try {
      const parsed = await call<ParsedCommand>("preview", { text: trimmed });
      if (!parsed) return;
      const motion = parsed.method === "arm.move_to" || parsed.method === "arm.jog";
      const reason = parsed.blocked || (motion ? armBlocked : "");
      if (reason) {
        setNotice(reason);
        return;
      }
      const recordSuccess = () => {
        setHistory(previous => [trimmed, ...previous.filter(item => item !== trimmed)].slice(0, 40));
        setText("");
        setNotice("");
      };
      if (parsed.method === "arm.move_to" || parsed.method === "arm.jog") {
        await send(parsed.method, parsed.args, recordSuccess);
      } else if ((await run("command", { text: trimmed })) !== undefined) {
        recordSuccess();
      }
    } catch (reason) {
      setNotice(String(reason));
    } finally {
      setRunning(false);
    }
  }

  return (
    <div className="panel stack repl-panel">
      <form
        className="repl-bar"
        onSubmit={event => {
          event.preventDefault();
          void execute(text);
        }}
      >
        <div className="repl-input-wrap">
          <Terminal size={14} className="repl-icon" aria-hidden="true" />
          <input
            className="mono"
            aria-label="Command"
            placeholder="e-30, jog e-30, sync, save pose1"
            value={text}
            onChange={e => {
              setText(e.target.value);
              if (notice) setNotice("");
            }}
          />
          <span
            className="info-tip"
            role="img"
            title="Examples: e-30 (offset target), jog e-30 (offset from live reading), sync, save pose1"
            aria-label="Command syntax help"
          >
            <HelpCircle size={13} aria-hidden="true" />
          </span>
        </div>
        <button type="submit" className="primary" disabled={!text.trim() || running}>
          <Play size={13} />
          Run
        </button>
      </form>
      {notice && <span className="panel-callout warn">{notice}</span>}
      <ManualOptions />
      {history.length > 0 && (
        <section className="panel-section">
          <h3 className="section-eyebrow">Recent</h3>
          <div className="repl-history">
            {history.map(entry => (
              <button
                type="button"
                key={entry}
                className="mono repl-history-chip"
                title="Load into command bar"
                onClick={() => {
                  setText(entry);
                  setNotice("");
                }}
              >
                {entry}
              </button>
            ))}
          </div>
        </section>
      )}
      {dialog}
    </div>
  );
}
