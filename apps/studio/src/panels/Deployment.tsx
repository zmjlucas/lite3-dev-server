import { useState } from "react";
import { Network, Search } from "lucide-react";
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
  return <div className="panel stack deploy-panel">
    <div className="panel-head">
      <h2>{diagnostics ? "Service diagnostics" : "Set up Lite3 Service"}</h2>
      <button type="button" className="deploy-profile mono" onClick={() => open("connection")}>
        <Network size={13}/>{selected.name} · {selected.host}
      </button>
    </div>
    <label>SSH password · ysc<input type="password" placeholder="Robot default" autoComplete="off" value={password}
      onChange={e => setPassword(e.target.value)}/></label>
    <div className="deploy-actions">
      <button type="button" className="primary" disabled={!!working} onClick={() => void service("inspect")}>
        <Search size={13}/>Inspect</button>
      {["status", "doctor", "logs"].map(action =>
        <button type="button" key={action} className="mono" disabled={!!working} onClick={() => void service(action)}>{action}</button>)}
    </div>
    {!diagnostics && <>
      <span className="panel-note">Inspect the host over SSH. Verify each new fingerprint with the operator.</span>
      {inspected && <div className="panel-card stack deploy-summary">
        <div className="deploy-summary-head">
          <span className={installed ? "badge ok" : "badge warn"}>
            {installed ? "Installed" : "No Lite3 Service installation"}
          </span>
          <span className="mono panel-path">{inspection.result.target}</span>
        </div>
        <div className="deploy-kv">
          <span>Selected service</span>
          <span className="mono">{inventory?.payload?.version ?? "—"}</span>
        </div>
        {!!missing.length && <div role="alert" className="panel-callout error">Ask the operator to install these robot requirements, then inspect again. {missing.join(", ")}</div>}
        {legacy && <span className="panel-callout warn">Existing service · {legacy}. Review the backup and replacement before activation.</span>}
      </div>}
      <section className="panel-section">
        <h3 className="section-eyebrow">Lifecycle</h3>
        <div className="grid2 deploy-lifecycle">{["Install", "Upgrade", "Restart", "Rollback"].map(action =>
          <button type="button" key={action} disabled={!canRun(action)}
            onClick={() => setConfirm(action)}>{action}</button>)}</div>
      </section>
    </>}
    {working && <div className="panel-callout focus">Running {working}…</div>}
    {progress.length > 0 && <div className="panel-code-wrap">
      <div className="panel-code-head"><span className="section-eyebrow">Progress</span></div>
      <pre className="mono panel-code">{progress.slice(-8).join("\n")}</pre>
    </div>}
    {output && <div className="panel-code-wrap">
      <div className="panel-code-head"><span className="section-eyebrow">Output</span></div>
      <pre className="mono panel-code">{JSON.stringify(output, null, 2)}</pre>
    </div>}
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
