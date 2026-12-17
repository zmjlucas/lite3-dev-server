import { useState } from "react";
import { Cable, Globe, Network, RotateCcw, Save, Terminal, Unplug } from "lucide-react";
import Dropdown from "../Dropdown";
import { defaultProfile, permissions, rememberProfile, target, useSession, viewerRequest } from "../session";
import type { Profile } from "../bridge/client";

export function ProfilePicker({ onPick, disabled }: { onPick?(): void; disabled?: boolean }) {
  const { state, profile, edit } = useSession();
  const savedDefault = state.profiles.some(item => item.name === defaultProfile.name);
  return <Dropdown label="Saved profile" icon={Network} disabled={disabled}
    value={savedDefault && profile === defaultProfile ? "" : profile.name || undefined}
    placeholder={profile.name || "Unsaved profile"}
    options={[
      { value: savedDefault ? "" : defaultProfile.name, label: savedDefault ? "Built-in default" : defaultProfile.name,
        detail: target(defaultProfile), icon: savedDefault ? RotateCcw : Network },
      ...state.profiles.map(item => ({ value: item.name, label: item.name, detail: target(item), icon: Network })),
    ]}
    onChange={name => {
      onPick?.();
      const selected = state.profiles.find(item => item.name === name);
      rememberProfile(selected);
      edit(selected ?? defaultProfile);
    }}/>;
}

export default function Connection() {
  const { state, profile, edit, run } = useSession();
  const [password, setPassword] = useState("");
  const { canEdit } = permissions(state);
  const route = profile.url != null ? "url" : profile.direct ? "http" : profile.jump ? "gateway" : "ssh";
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
        <ProfilePicker disabled={!canEdit} onPick={() => setPassword("")}/>
      </label>
      <div className="grid2">
        <label>Name<input value={profile.name} onChange={e => update({ name: e.target.value })}/></label>
        <label>Route<Dropdown label="Route" value={route} disabled={!canEdit} options={[
          { value: "ssh", label: "Managed SSH", detail: "Detect a route to the robot", icon: Terminal },
          { value: "gateway", label: "SSH via gateway", detail: "Use a jump host", icon: Network },
          { value: "http", label: "Direct HTTP", detail: "Use the host and port", icon: Network },
          { value: "url", label: "External URL", detail: "Use a service URL", icon: Globe },
        ]} onChange={next => {
          if (next === route) return;
          setPassword("");
          update({ url: next === "url" ? "http://192.168.1.103:8080" : null, jump: next === "gateway" ? "192.168.2.1" : null, direct: next === "http" });
        }}/></label>
      </div>
      <div className="grid2">
        <label>Perception host<input value={profile.host} onChange={e => update({ host: e.target.value })}/></label>
        <label>HTTP port<input type="number" min="1" max="65535" value={profile.port}
          onChange={e => update({ port: Number(e.target.value) })}/></label>
      </div>
      {route === "url" && <label>Service URL<input type="url" value={profile.url ?? ""}
        onChange={e => update({ url: e.target.value })}/></label>}
      {(route === "ssh" || route === "gateway") && <div className="grid2">
        <label>Jump host<input placeholder="Automatic" value={profile.jump ?? ""}
          onChange={e => update({ jump: e.target.value || null })}/></label>
        <label>SSH password · ysc<input type="password" placeholder="Robot default" autoComplete="off" value={password}
          onChange={e => setPassword(e.target.value)}/></label>
      </div>}
      <details>
        <summary>Motion requirements</summary>
        <div className="stack">
          <div className="grid2">{Object.entries({
            max_speed: "Max speed (m/s or rad/s)", max_duration: "Max duration (s)", tolerance_deg: "Dog posture check tolerance (°)",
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
      <button type="button" onClick={async () => {
        if (await run("save_profile", { profile })) rememberProfile(profile);
      }}><Save size={14}/>Save profile</button>
    </fieldset>
    <span className="muted">Target · {target(state.profile ?? profile)}</span>
    {state.connected ?
      <button type="button" disabled={state.controlling || !!state.busy || !!state.recording} onClick={() => void run("disconnect")}>
        <Unplug size={15}/>Disconnect</button> :
      <button type="button" className="primary" disabled={!canEdit} onClick={() => {
        void run("connect", viewerRequest(profile, password));
        setPassword("");
      }}><Cable size={15}/>Connect as viewer</button>}
    {!canEdit && <span className="muted">End Studio work and disconnect to edit the profile.</span>}
  </div>;
}
