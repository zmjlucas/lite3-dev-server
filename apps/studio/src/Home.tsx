import type { ReactNode } from "react";
import { open as openFile } from "@tauri-apps/plugin-dialog";
import { ArrowLeft, Cable, Ellipsis, FileVideo, ListOrdered, LoaderCircle, Pencil } from "lucide-react";
import logo from "../src-tauri/icons/studio.svg";
import Dropdown from "./Dropdown";
import { ProfilePicker } from "./panels/Connection";
import { permissions, target, useSession, viewerRequest } from "./session";
import Settings, { type SettingsProps } from "./Settings";
import { titles, type PanelId } from "./workspace/presets";
import { panelIcons } from "./workspace/panelIcons";
import "./home.css";

type Props = SettingsProps & {
  tool?: PanelId;
  back(): void;
  children: ReactNode;
  alert: ReactNode;
  exited: boolean;
  onError(message: string): void;
};

export default function Home({ tool, back, children, alert, exited, onError, ...settings }: Props) {
  const { state, profile, open, run } = useSession();
  const progress = state.busy === "connect" ? "Connecting…" : state.busy === "startup" ? "Loading profiles…" : "";
  const disabled = exited || !permissions(state).canEdit;
  const tools: PanelId[] = ["sequence", "deployment", "diagnostics", "logs"];

  return <div className="studio-home">
    <header className="home-header">
      <div className="brand"><img src={logo} width={28} height={28} alt=""/>Lite3 Studio</div>
      {tool && <>
        <span className="home-divider"/>
        <button type="button" className="home-link" onClick={back}><ArrowLeft size={15}/>
          {tool === "python" ? "Sequence Editor" : "Back to home"}
        </button>
      </>}
      <Settings {...settings} expanded/>
    </header>
    {tool ? <section className="home-tool" data-tool={tool} aria-label={titles[tool]}>
      {alert}
      {children}
    </section> :
      <section className="connect-screen" aria-labelledby="connect-title">
        <div className="connect-intro">
          <h1 id="connect-title">Connect to a robot</h1>
          <p>Choose a profile to view cameras and robot status.</p>
        </div>
        <div className="profile-label">
          <span>Connection profile</span>
          <button type="button" className="home-link" disabled={disabled} onClick={() => open("connection")}>
            <Pencil size={13}/>Edit profile
          </button>
        </div>
        <ProfilePicker disabled={disabled} onPick={() => onError("")}/>
        <div className="connect-target">
          <span>{profile.url != null ? "External URL" : profile.direct ? "Direct HTTP" : profile.jump ? "SSH via gateway" : "Managed SSH"}</span>
          <span>{target(profile)}</span>
        </div>
        <button type="button" className="primary connect-submit" disabled={disabled} aria-live="polite"
          onClick={() => void run("connect", viewerRequest(profile))}>
          {progress ? <><LoaderCircle size={16} className="connecting"/>{progress}</> :
            <><Cable size={17}/>Connect as viewer</>}
        </button>
        {alert}
        <button type="button" className="home-link setup-link" disabled={disabled} onClick={() => open("deployment")}>
          Set up Lite3 Service
        </button>
        <div className="home-links">
          <button type="button" className="home-link" disabled={disabled} onClick={async () => {
            try {
              const path = await openFile({ filters: [{ name: "Recording", extensions: ["mcap", "zip", "jsonl"] }] });
              if (path) {
                onError("");
                await run("recording", { op: "open", path });
              }
            } catch (reason) {
              onError(String(reason));
            }
          }}><FileVideo size={15}/>Open recording</button>
          <span className="home-divider"/>
          <Dropdown label="More" className="home-link" placeholder="More" value="" icon={Ellipsis}
            disabled={disabled} onChange={value => open(value as PanelId)}
            options={tools.map(value => ({ value, label: titles[value], icon: panelIcons[value] }))}/>
        </div>
        {state.modified && <button type="button" className="home-link" disabled={disabled} onClick={() => open("sequence")}>
          <ListOrdered size={15}/>Resume unsaved sequence
        </button>}
      </section>}
  </div>;
}
