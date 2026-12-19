import { BookOpen, Moon, Settings as Gear, Sun } from "lucide-react";
import type { Theme } from "./theme";
import { ArmDefaults } from "./arm/ArmSettings";
import "./settings.css";

export type SettingsProps = {
  theme: Theme;
  replay?(): void;
  onChange: (theme: Theme) => void;
  onOpen?(): void;
};

export function SettingsContent({
  theme,
  onChange,
  replay,
  onClose,
}: SettingsProps & { onClose?(): void }) {
  return (
    <div className="panel stack settings-window">
      <fieldset className="settings-section">
        <legend>Appearance</legend>
        <div className="grid2">
          {(["light", "dark"] as const).map(value => {
            const Icon = value === "light" ? Sun : Moon;
            return (
              <label className="theme-choice" key={value}>
                <span className="theme-preview" data-theme={value} aria-hidden="true">
                  <span className="preview-topbar">
                    <i />
                    <i />
                  </span>
                  <span className="preview-sidebar" />
                  <span className="preview-stage" />
                  <span className="preview-panel" />
                </span>
                <span className="row theme-choice-meta">
                  <Icon size={14} strokeWidth={1.7} aria-hidden="true" />
                  <span>{value === "light" ? "Light" : "Dark"}</span>
                  <input
                    type="radio"
                    name="theme"
                    value={value}
                    checked={theme === value}
                    onChange={() => onChange(value)}
                  />
                </span>
              </label>
            );
          })}
        </div>
      </fieldset>
      <hr className="settings-divider" />
      <ArmDefaults />
      {replay && (
        <>
          <hr className="settings-divider" />
          <button
            type="button"
            className="tutorial-replay"
            onClick={() => {
              onClose?.();
              replay();
            }}
          >
            <BookOpen size={14} strokeWidth={1.7} aria-hidden="true" />
            Replay tour
          </button>
        </>
      )}
    </div>
  );
}

export default function Settings({
  onOpen,
  expanded,
}: Pick<SettingsProps, "onOpen"> & { expanded: boolean }) {
  return (
    <button
      type="button"
      className="settings-trigger"
      title="Settings"
      aria-label="Settings"
      onClick={onOpen}
    >
      <Gear size={16} strokeWidth={1.7} aria-hidden="true" />
      {expanded && <span className="sidebar-label">Settings</span>}
    </button>
  );
}
