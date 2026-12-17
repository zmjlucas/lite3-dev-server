import { useState } from "react";
import { Search } from "lucide-react";
import { Confirm } from "../TopBar";
import { permissions, useSession } from "../session";

export default function Deployment({ diagnostics = false }: {diagnostics?: boolean}) {
  const { state, profile, open, run, progress } = useSession();
  const [password, setPassword] = useState("");
  const [output, setOutput] = useState<any>();
  const [inspection, setInspection] = useState<any>();
  const [confirm, setConfirm] = useState("");
  const [working, setWorking] = useState("");
  const selected = state.profile ?? profile;
  const key = JSON.stringify(selected);
  const inspected = inspection?.key === key && !!inspection?.result;
  const inventory = inspection?.result?.data;
  const build = confirm === "Rollback" ? inventory?.previous_build :
    confirm === "Restart" ? inventory?.selected_build || inventory?.build_id : inspection?.result?.build_id;
  const mayChange = !state.controlling && !state.reviewing && !state.recording && !state.busy &&
    (!state.connected || permissions(state).idle || !state.controlCompatible);
  async function service(action: string) {
    setWorking(action);
    if (action === "inspect") setInspection(undefined);
    const result = await run("service", { action, profile: selected, password: password || undefined });
    setWorking("");
    setOutput(result);
    if (action === "inspect" && result) setInspection({ key, result });
    if (!["inspect", "logs", "status", "doctor"].includes(action)) {
      setInspection(undefined);
      setPassword("");
    }
  }
  return <div className="panel stack">
    <h2>{diagnostics ? "Service diagnostics" : "Server deployment"}</h2>
    <button onClick={() => open("connection")}>{selected.name} · {selected.host}</button>
    <label>SSH password · ysc<input type="password" autoComplete="off" value={password}
      onChange={e => setPassword(e.target.value)}/></label>
    <div className="row">
      <button disabled={!!working} onClick={() => void service("inspect")}><Search size={14}/>Inspect</button>
      {["status", "doctor", "logs"].map(action =>
        <button key={action} disabled={!!working} onClick={() => void service(action)}>{action}</button>)}
    </div>
    {!diagnostics && <>
      <span className="muted">Inspect the target before activation. The service checks for idle control.</span>
      <div className="grid2">{["Install", "Upgrade", "Restart", "Rollback"].map(action =>
        <button key={action} disabled={!inspected || !mayChange || !!working}
          onClick={() => setConfirm(action)}>{action}</button>)}</div>
    </>}
    {working && <div className="accent">Running {working}…</div>}
    {progress.length > 0 && <pre>{progress.slice(-8).join("\n")}</pre>}
    {output && <pre>{JSON.stringify(output, null, 2)}</pre>}
    {confirm && inspected && <Confirm title={confirm + " Lite3 Server"} accept={confirm}
      close={() => setConfirm("")} submit={() => { if (mayChange) void service(confirm.toLowerCase()); }}>
      <b>{selected.name} · {inspection.result.target || selected.host}</b>
      <div>Current version · {state.service ?? "See inspection results"}</div>
      <div>Build · {build || "—"}</div>
      <div>Backup · {inspection.result.backup ?? "Unknown"}</div>
      <pre>{JSON.stringify(inspection.result.data ?? inspection.result.output, null, 2)}</pre>
    </Confirm>}
  </div>;
}
