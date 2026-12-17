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
  const inventory = inspected ? inspection.result.data : undefined;
  const missing: string[] = inventory?.missing ?? [];
  const installed = inventory?.installed;
  const legacy = inventory?.legacy_units?.join(", ");
  const canRun = (action: string) => {
    if (!inspected || !mayChange || working) return false;
    if (action === "Rollback") return !!inventory?.previous_build;
    if (action === "Restart") return installed;
    return !missing.length && (action === "Install" ? !installed : installed);
  };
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
    <h2>{diagnostics ? "Service diagnostics" : "Set up Lite3 Service"}</h2>
    <button type="button" onClick={() => open("connection")}>{selected.name} · {selected.host}</button>
    <label>SSH password · ysc<input type="password" placeholder="Robot default" autoComplete="off" value={password}
      onChange={e => setPassword(e.target.value)}/></label>
    <div className="row">
      <button type="button" disabled={!!working} onClick={() => void service("inspect")}><Search size={14}/>Inspect</button>
      {["status", "doctor", "logs"].map(action =>
        <button type="button" key={action} disabled={!!working} onClick={() => void service(action)}>{action}</button>)}
    </div>
    {!diagnostics && <>
      <span className="muted">Inspect the host over SSH. Verify each new fingerprint with the operator.</span>
      {inspected && <div className="stack">
        <b>{installed ? "Installed" : "No Lite3 Service installation"} · {inspection.result.target}</b>
        <span>Selected service · {inventory?.payload?.version}</span>
        {!!missing.length && <div role="alert" className="alert">Ask the operator to install these robot requirements, then inspect again. {missing.join(", ")}</div>}
        {legacy && <span>Existing service · {legacy}. Review the backup and replacement before activation.</span>}
      </div>}
      <div className="grid2">{["Install", "Upgrade", "Restart", "Rollback"].map(action =>
        <button type="button" key={action} disabled={!canRun(action)}
          onClick={() => setConfirm(action)}>{action}</button>)}</div>
    </>}
    {working && <div className="accent">Running {working}…</div>}
    {progress.length > 0 && <pre>{progress.slice(-8).join("\n")}</pre>}
    {output && <pre>{JSON.stringify(output, null, 2)}</pre>}
    {confirm && inspected && <Confirm title={confirm + " Lite3 Service"} accept={confirm}
      close={() => setConfirm("")} submit={() => { if (mayChange) void service(confirm.toLowerCase()); }}>
      <b>{selected.name} · {inspection.result.target || selected.host}</b>
      <div>Current version · {inventory?.release ?? state.service ?? "No running version"}</div>
      <div>Build · {build || "—"}</div>
      {(confirm === "Install" || confirm === "Upgrade") && <>
        <p>Studio will activate Lite3 Service and restart it. Check that the dog is disarmed and all arm operations have finished.</p>
        {installed && <p>Studio retains the previous build and replaces the previous backup archive. Save any backup you need first. To restore the previous build, inspect the host and select Rollback.</p>}
        {legacy && <p>Earlier units · {legacy}. Keep their files and boot settings for manual restoration. Rollback applies to versions installed as lite3.service.</p>}
      </>}
      <pre>{JSON.stringify(inspection.result.data ?? inspection.result.output, null, 2)}</pre>
    </Confirm>}
  </div>;
}
