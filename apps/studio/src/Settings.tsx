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
    <button type="button" className="settings-trigger" title="Settings" aria-label="Settings"
      popoverTarget="settings" aria-haspopup="dialog">
      <Gear size={17} strokeWidth={1.7}/>{expanded && "Settings"}
    </button>
    <section id="settings" popover="auto" role="dialog" aria-labelledby="settings-title">
      <header className="row">
        <h2 id="settings-title">Settings</h2>
        <button type="button" aria-label="Close settings" title="Close settings" popoverTarget="settings" popoverTargetAction="hide">
          <X size={16}/>
        </button>
      </header>
      <fieldset>
        <legend>Theme</legend>
        <div className="grid2">
          {(["light", "dark"] as const).map(value => {
            const Icon = value === "light" ? Sun : Moon;
            return <label className="theme-choice" key={value}>
              <span className="theme-preview" data-theme={value} aria-hidden="true">
                <span/><span/><span/>
              </span>
              <span className="row">
                <Icon size={15}/>{value === "light" ? "Light" : "Dark"}
                <input type="radio" name="theme" value={value} checked={theme === value}
                  onChange={() => onChange(value)}/>
              </span>
            </label>;
          })}
        </div>
      </fieldset>
      <ArmDefaults/>
      {replay && <button type="button" className="tutorial-replay" popoverTarget="settings" popoverTargetAction="hide"
        onClick={replay}><BookOpen size={15}/>Replay tutorial</button>}
    </section>
  </>;
}
