import type { ReactNode } from "react";
import { open as openFile } from "@tauri-apps/plugin-dialog";
import {
  ArrowLeft,
  Cable,
  ChevronRight,
  FileVideo,
  LoaderCircle,
  Moon,
  Pencil,
  Search,
  Sun,
} from "lucide-react";
import logo from "../src-tauri/icons/studio.svg";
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
  onOpenPalette(): void;
};

function paletteShortcut(): string {
  const platform = typeof navigator !== "undefined" ? navigator.platform : "";
  return /Mac|iPhone|iPad|iPod/i.test(platform) ? "⌘K" : "Ctrl+K";
}

export default function Home({
  tool,
  back,
  children,
  alert,
  exited,
  onError,
  onOpenPalette,
  ...settings
}: Props) {
  const { state, profile, open, run } = useSession();
  const progress = state.busy === "connect" ? "Connecting…" : state.busy === "startup" ? "Loading profiles…" : "";
  const disabled = exited || !permissions(state).canEdit;
  const route =
    profile.url != null ? "External URL" : profile.direct ? "Direct HTTP" : profile.jump ? "SSH via gateway" : "Managed SSH";
  const nextTheme = settings.theme === "light" ? "dark" : "light";
  const ThemeIcon = settings.theme === "light" ? Moon : Sun;
  const themeLabel = nextTheme === "dark" ? "Switch to Dark theme" : "Switch to Light theme";
  const shortcut = paletteShortcut();

  const SequenceIcon = panelIcons.sequence;
  const DeploymentIcon = panelIcons.deployment;
  const DiagnosticsIcon = panelIcons.diagnostics;
  const LogsIcon = panelIcons.logs;

  async function openRecording() {
    try {
      const path = await openFile({ filters: [{ name: "Recording", extensions: ["mcap", "zip", "jsonl"] }] });
      if (path) {
        onError("");
        await run("recording", { op: "open", path });
      }
    } catch (reason) {
      onError(String(reason));
    }
  }

  return (
    <div className="studio-home">
      <header className="home-header">
        <div className="brand">
          <img src={logo} width={20} height={20} alt="" />
          <span>Lite3 Studio</span>
        </div>
        {tool && (
          <>
            <span className="home-divider" aria-hidden="true" />
            <button type="button" className="home-link" onClick={back}>
              <ArrowLeft size={14} aria-hidden="true" />
              {tool === "python" ? "Sequence Editor" : "Back to home"}
            </button>
            <span className="home-divider" aria-hidden="true" />
            <span className="home-tool-title">{titles[tool]}</span>
          </>
        )}
        <div className="home-header-actions">
          <button
            type="button"
            className="home-link home-palette-trigger"
            aria-label="Command palette"
            title={`Command palette (${shortcut})`}
            onClick={onOpenPalette}
          >
            <Search size={14} aria-hidden="true" />
            <kbd>{shortcut}</kbd>
          </button>
          <button
            type="button"
            className="home-link home-icon-btn"
            aria-label={themeLabel}
            title={themeLabel}
            onClick={() => settings.onChange(nextTheme)}
          >
            <ThemeIcon size={15} strokeWidth={1.7} aria-hidden="true" />
          </button>
          <Settings onOpen={settings.onOpen} expanded={false} />
        </div>
      </header>

      {tool ? (
        <section className="home-tool" data-tool={tool} aria-label={titles[tool]}>
          {alert}
          {children}
        </section>
      ) : (
        <div className="launcher-wrap">
          <section className="launcher-card" aria-labelledby="connect-title">
            <div className="launcher-connect">
              <span className="launcher-eyebrow">Robot connection</span>
              <h1 id="connect-title">Connect to a robot</h1>
              <p className="launcher-subtitle">Select a robot profile to start viewing cameras and telemetry.</p>

              <div className="profile-label">
                <span>Connection profile</span>
                <button
                  type="button"
                  className="home-link edit-profile-link"
                  disabled={disabled}
                  onClick={() => open("connection")}
                >
                  <Pencil size={12} aria-hidden="true" />
                  Edit profile
                </button>
              </div>
              <ProfilePicker disabled={disabled} onPick={() => onError("")} />

              <dl className="connect-specs">
                <div>
                  <dt>Route</dt>
                  <dd>{route}</dd>
                </div>
                <div>
                  <dt>Target</dt>
                  <dd className="mono">{target(profile)}</dd>
                </div>
              </dl>

              <button
                type="button"
                className="primary connect-submit"
                disabled={disabled}
                aria-live="polite"
                onClick={() => void run("connect", viewerRequest(profile))}
              >
                {progress ? (
                  <>
                    <LoaderCircle size={15} className="connecting" aria-hidden="true" />
                    {progress}
                  </>
                ) : (
                  <>
                    <Cable size={16} aria-hidden="true" />
                    Connect
                  </>
                )}
              </button>
              {alert}
              <button
                type="button"
                className="home-link setup-link"
                disabled={disabled}
                onClick={() => open("deployment")}
              >
                Set up Lite3 Service
              </button>
            </div>

            <section className="launcher-tools" aria-labelledby="workbench-title">
              <span id="workbench-title" className="launcher-eyebrow">Offline workbench</span>
              <div className="tool-list">
                <button type="button" className="tool-row" disabled={disabled} onClick={() => void openRecording()}>
                  <span className="tool-row-icon" aria-hidden="true">
                    <FileVideo size={16} strokeWidth={1.7} />
                  </span>
                  <span className="tool-row-copy">
                    <span className="tool-row-title">Open recording</span>
                    <span className="tool-row-desc">Review .mcap, .zip, or .jsonl playback</span>
                  </span>
                  <ChevronRight size={14} className="tool-row-arrow" aria-hidden="true" />
                </button>

                <button type="button" className="tool-row" disabled={disabled} onClick={() => open("sequence")}>
                  <span className="tool-row-icon" aria-hidden="true">
                    <SequenceIcon size={16} strokeWidth={1.7} />
                  </span>
                  <span className="tool-row-copy">
                    <span className="tool-row-title">
                      Sequence Editor
                      {state.modified && <span className="badge warn">Unsaved</span>}
                    </span>
                    <span className="tool-row-desc">Author and export motion programs</span>
                  </span>
                  <ChevronRight size={14} className="tool-row-arrow" aria-hidden="true" />
                </button>

                <button type="button" className="tool-row" disabled={disabled} onClick={() => open("deployment")}>
                  <span className="tool-row-icon" aria-hidden="true">
                    <DeploymentIcon size={16} strokeWidth={1.7} />
                  </span>
                  <span className="tool-row-copy">
                    <span className="tool-row-title">Service Setup</span>
                    <span className="tool-row-desc">Inspect, install, or upgrade Lite3 Service</span>
                  </span>
                  <ChevronRight size={14} className="tool-row-arrow" aria-hidden="true" />
                </button>

                <button type="button" className="tool-row" disabled={disabled} onClick={() => open("diagnostics")}>
                  <span className="tool-row-icon" aria-hidden="true">
                    <DiagnosticsIcon size={16} strokeWidth={1.7} />
                  </span>
                  <span className="tool-row-copy">
                    <span className="tool-row-title">Diagnostics</span>
                    <span className="tool-row-desc">Check SDK &amp; service compatibility</span>
                  </span>
                  <ChevronRight size={14} className="tool-row-arrow" aria-hidden="true" />
                </button>

                <button type="button" className="tool-row" disabled={disabled} onClick={() => open("logs")}>
                  <span className="tool-row-icon" aria-hidden="true">
                    <LogsIcon size={16} strokeWidth={1.7} />
                  </span>
                  <span className="tool-row-copy">
                    <span className="tool-row-title">Event Logs</span>
                    <span className="tool-row-desc">Inspect local Studio session logs</span>
                  </span>
                  <ChevronRight size={14} className="tool-row-arrow" aria-hidden="true" />
                </button>
              </div>
            </section>
          </section>
        </div>
      )}
    </div>
  );
}
