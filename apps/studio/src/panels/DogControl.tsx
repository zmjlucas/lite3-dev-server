import { useEffect, useRef, useState } from "react";
import { Keyboard } from "lucide-react";
import { DriveInput } from "../input/drive";
import { bindings } from "../input/bindings";
import { permissions, useSession } from "../session";

export default function DogControl() {
  const { state, run } = useSession();
  const [speed, setSpeed] = useState(0.1);
  const [turn, setTurn] = useState(0.2);
  const [duration, setDuration] = useState(1);
  const [keyboard, setKeyboard] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const pad = useRef<HTMLFieldSetElement>(null);
  const { blocked } = permissions(state);
  const allowed = !blocked && state.status?.capabilities?.dog;
  const [drive] = useState(() => new DriveInput(
    async (method, args) => (await run("execute", { method, args })) !== undefined,
    () => {
      const target = pad.current;
      return !!target && target.isConnected && target.ownerDocument.activeElement === target &&
        target.ownerDocument.hasFocus() && !target.ownerDocument.hidden && target.offsetWidth > 0;
    },
  ));

  useEffect(() => () => drive.disable(), [drive]);
  useEffect(() => {
    if (!state.controlling || !state.connected || state.reviewing || state.status?.estop) {
      drive.disable();
      setKeyboard(false);
    }
  }, [drive, state.controlling, state.connected, state.reviewing, state.status?.estop]);

  async function toggle() {
    if (keyboard) {
      drive.disable();
      setKeyboard(false);
      return;
    }
    setPreparing(true);
    if (await drive.enable()) {
      setKeyboard(true);
      pad.current?.focus();
    }
    setPreparing(false);
  }

  function execute(method: string, args = {}) {
    void run("execute", { method: "dog." + method, args });
  }

  const dog = state.status?.dog;
  return <div className="panel stack">
    <div className="row"><h2>Dog control</h2><span className="badge">{dog?.feedback?.posture ?? "Unknown"}</span></div>
    <div className="muted">{blocked || dog?.feedback?.reason || "Ready for a command"}</div>
    <fieldset className="grid2" disabled={!allowed || keyboard || preparing}>
      <button type="button" onClick={() => execute("stand_up")}>Stand up</button>
      <button type="button" onClick={() => execute("lie_down")}>Lie down</button>
      <button type="button" onClick={() => execute("stand_still", { duration })}>Stand still</button>
      <button type="button" disabled={!dog?.crawl_supported} onClick={() => execute("toggle_crawl")}>Toggle crawl</button>
      <button type="button" onClick={() => execute("set_autonomous", { enabled: true })}>Autonomous on</button>
      <button type="button" onClick={() => execute("set_autonomous", { enabled: false })}>Autonomous off</button>
    </fieldset>
    <h3>{keyboard ? "Continuous drive" : "Timed movement"}</h3>
    <div className="grid3">
      <label>Speed (m/s)<input type="number" min="0.01" max="1" step="0.01" value={speed}
        onChange={e => setSpeed(Number(e.target.value))}/></label>
      <label>Turn (rad/s)<input type="number" min="0.01" max="0.3" step="0.01" value={turn}
        onChange={e => setTurn(Number(e.target.value))}/></label>
      <label>Time (s)<input type="number" min="0.1" max="10" step="0.1" value={duration} disabled={keyboard}
        onChange={e => setDuration(Number(e.target.value))}/></label>
    </div>
    {keyboard && (speed <= 0 || turn <= 0) &&
      <span className="warn">Enter a positive speed for each direction you want to use.</span>}
    <button type="button" className={keyboard ? "primary" : ""} disabled={preparing || (!allowed && !keyboard)}
      onClick={() => void toggle()}><Keyboard size={15}/>
      {keyboard ? "Disable keyboard" : preparing ? "Preparing…" : "Enable keyboard"}</button>
    <fieldset aria-label="Dog movement" className="drive-pad grid3" ref={pad} tabIndex={keyboard ? 0 : -1}
      onMouseDown={e => { if (keyboard) { e.preventDefault(); pad.current?.focus(); } }}
      onBlur={() => drive.release()} onKeyDown={e => {
        if (keyboard && Object.hasOwn(bindings, e.code) && !e.ctrlKey && !e.altKey && !e.metaKey) {
          e.preventDefault();
          drive.press(e.code, e.repeat, speed, turn);
        }
      }} onKeyUp={e => drive.release(e.code)}>
      {Object.entries(bindings).map(([code, [method, label, axis]]) =>
        keyboard ? <span key={code}><kbd>{code.slice(-1)}</kbd>{label}</span> :
          <button type="button" key={code} disabled={!allowed || preparing} onClick={() =>
            execute(method, { speed: axis === "yaw" ? turn : speed, duration })}>{label}</button>)}
    </fieldset>
    {keyboard && <span className="muted">Focus the pad. Hold one key to drive. Release it to stop.</span>}
    <span className="muted">Phase · {dog?.phase || "—"}</span>
  </div>;
}
