import { useState } from "react";
import { Cable, Save, Unplug } from "lucide-react";
import { defaultProfile, permissions, target, useSession } from "../session";
import type { Profile } from "../bridge/client";

export default function Connection() {
  const { state, profile, edit, run } = useSession();
  const [password, setPassword] = useState("");
  const { canEdit } = permissions(state);
  const route = profile.url != null ? "url" : profile.direct ? "http" : "ssh";
  const update = (delta: Partial<Profile>) => { if (canEdit) edit({ ...profile, ...delta }); };
  const requirements = profile.constraints ?? {};
  function limit(key: string, value: unknown) {
    const next = { ...requirements, [key]: value };
    if (value === undefined) delete next[key];
    update({ constraints: next });
  }
  const cameras = (requirements.cameras as string[]) ?? [];
  return <div className="panel stack">
    <h2>Connection profile</h2>
    <fieldset disabled={!canEdit} className="stack">
      <label>Saved profile
        <select value={profile.name} onChange={e => {
          setPassword("");
          edit(state.profiles.find(p => p.name === e.target.value) ?? defaultProfile);
        }}>
          <option value="">Load defaults</option>
          {state.profiles.map(p => <option key={p.name} value={p.name}>{p.name}</option>)}
        </select>
      </label>
      <div className="grid2">
        <label>Name<input value={profile.name} onChange={e => update({ name: e.target.value })}/></label>
        <label>Route<select value={route} onChange={e => {
          const route = e.target.value;
          setPassword("");
          update({ url: route === "url" ? "http://192.168.1.103:8080" : null, jump: null, direct: route === "http" });
        }}>
          <option value="ssh">Managed SSH</option><option value="http">Direct HTTP</option>
          <option value="url">External URL</option>
        </select></label>
      </div>
      <div className="grid2">
        <label>Perception host<input value={profile.host} onChange={e => update({ host: e.target.value })}/></label>
        <label>HTTP port<input type="number" min="1" max="65535" value={profile.port}
          onChange={e => update({ port: Number(e.target.value) })}/></label>
      </div>
      {route === "url" && <label>Service URL<input type="url" value={profile.url ?? ""}
        onChange={e => update({ url: e.target.value })}/></label>}
      {route === "ssh" && <div className="grid2">
        <label>Jump host (optional)<input placeholder="192.168.2.1" value={profile.jump ?? ""}
          onChange={e => update({ jump: e.target.value || null })}/></label>
        <label>SSH password · ysc<input type="password" autoComplete="off" value={password}
          onChange={e => setPassword(e.target.value)}/></label>
      </div>}
      <details>
        <summary>Motion requirements</summary>
        <div className="stack">
          <div className="grid2">{Object.entries({
            max_speed: "Max speed (m/s or rad/s)", max_duration: "Max duration (s)", tolerance_deg: "Tolerance (°)",
          }).map(([key, label]) => <label key={key}>{label}
            <input type="number" min="0" step="any" value={String(requirements[key] ?? "")} placeholder="Default"
              onChange={e => limit(key, e.target.value === "" ? undefined : Number(e.target.value))}/>
          </label>)}</div>
          <label><input type="checkbox" checked={!!requirements.fresh_arm}
            onChange={e => limit("fresh_arm", e.target.checked)}/> Require fresh arm feedback</label>
          <span>Required cameras</span>
          <div className="row">{["wide_angle", "arm", "depth"].map(camera => <label key={camera}>
            <input type="checkbox" checked={cameras.includes(camera)} onChange={e => limit("cameras",
              e.target.checked ? [...cameras, camera] : cameras.filter(c => c !== camera))}/>
            {camera.replace("_", " ")}</label>)}</div>
          {["stand_up", "lie_down"].map(action => {
            const pose = (requirements[action] as Record<string, number>) ?? {};
            return <div key={action}><h3>Before {action.replace("_", " ")} (°)</h3>
              <div className="grid2">{["base", "shoulder", "elbow", "wrist", "hand"].map(joint =>
                <label key={joint}>{joint}<input type="number" step="any" value={pose[joint] ?? ""}
                  onChange={e => {
                    const next = { ...pose };
                    if (e.target.value) next[joint] = Number(e.target.value);
                    else delete next[joint];
                    limit(action, next);
                  }}/></label>)}</div>
            </div>;
          })}
        </div>
      </details>
      <button onClick={() => void run("save_profile", { profile })}><Save size={14}/>Save profile</button>
    </fieldset>
    <span className="muted">Target · {target(state.profile ?? profile)}</span>
    {state.connected ?
      <button disabled={state.controlling || !!state.busy || !!state.recording} onClick={() => void run("disconnect")}>
        <Unplug size={15}/>Disconnect</button> :
      <button className="primary" disabled={!canEdit} onClick={() => {
        void run("connect", { profile, password: password || undefined });
        setPassword("");
      }}><Cable size={15}/>Connect as viewer</button>}
    {!canEdit && <span className="muted">End Studio work and disconnect to edit the profile.</span>}
  </div>;
}
