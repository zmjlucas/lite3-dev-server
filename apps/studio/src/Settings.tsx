import { BookOpen, Moon, Settings as Gear, Sun, X } from "lucide-react";
import type { Theme } from "./theme";
import { ArmDefaults } from "./arm/ArmSettings";
import "./settings.css";

export type SettingsProps = {
  theme: Theme;
  replay?(): void;
  onChange: (theme: Theme) => void;
};

export default function Settings({ theme, onChange, expanded, replay }: SettingsProps & { expanded: boolean }) {
  return <>
    <button
      type="button"
      className="settings-trigger"
      title="Settings"
      aria-label="Settings"
      popoverTarget="settings"
      aria-haspopup="dialog"
    >
      <Gear size={16} strokeWidth={1.7} aria-hidden="true" />
      {expanded && <span className="sidebar-label">Settings</span>}
    </button>
    <section id="settings" popover="auto" role="dialog" aria-labelledby="settings-title">
      <header className="settings-header">
        <h2 id="settings-title">Settings</h2>
        <button
          type="button"
          className="settings-close"
          aria-label="Close settings"
          title="Close settings"
          popoverTarget="settings"
          popoverTargetAction="hide"
        >
          <X size={15} />
        </button>
      </header>
      <div className="settings-section">
        <fieldset>
          <legend>Theme</legend>
          <div className="grid2">
            {(["light", "dark"] as const).map(value => {
              const Icon = value === "light" ? Sun : Moon;
              return <label className="theme-choice" key={value}>
                <span className="theme-preview" data-theme={value} aria-hidden="true">
                  <span className="tp-bar"><i /><i /></span>
                  <span className="tp-side"><i /><i /><i /></span>
                  <span className="tp-stage">
                    <span className="tp-stage-tabs"><i /></span>
                  </span>
                  <span className="tp-panel">
                    <span className="tp-panel-tabs" />
                    <span className="tp-rows"><i /><i /><i /></span>
                  </span>
                </span>
                <span className="theme-choice-meta">
                  <Icon size={14} aria-hidden="true" />
                  <span>{value === "light" ? "Light" : "Dark"}</span>
                  <input
                    type="radio"
                    name="theme"
                    value={value}
                    checked={theme === value}
                    onChange={() => onChange(value)}
                  />
                </span>
              </label>;
            })}
          </div>
        </fieldset>
      </div>
      <div className="settings-section">
        <ArmDefaults />
      </div>
      {replay && <div className="settings-section settings-footer">
        <button
          type="button"
          className="tutorial-replay"
          popoverTarget="settings"
          popoverTargetAction="hide"
          onClick={replay}
        >
          <BookOpen size={14} aria-hidden="true" />
          Replay tutorial
        </button>
      </div>}
    </section>
  </>;
}
