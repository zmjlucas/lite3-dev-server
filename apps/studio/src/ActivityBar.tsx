import { useState } from "react";
import { HardDriveUpload, Moon, PanelLeftClose, PanelLeftOpen, Search, Sun } from "lucide-react";
import { titles, type PanelId } from "./workspace/presets";
import { panelIcons } from "./workspace/panelIcons";
import { panelIndicator, sidebarGroups } from "./sidebarGroups";
import Settings, { type SettingsProps } from "./Settings";
import { useSession } from "./session";

type ActivityBarProps = SettingsProps & {
  openPanels?: ReadonlySet<PanelId>;
  activePanel?: PanelId;
  onOpenPalette(): void;
  onOpenDeployment(): void;
};

function paletteShortcut(): string {
  const platform = typeof navigator !== "undefined" ? navigator.platform : "";
  return /Mac|iPhone|iPad|iPod/i.test(platform) ? "⌘K" : "Ctrl+K";
}

export default function ActivityBar({
  openPanels,
  activePanel,
  onOpenPalette,
  onOpenDeployment,
  ...settings
}: ActivityBarProps) {
  const { open } = useSession();
  const [expanded, setExpanded] = useState(false);
  const nextTheme = settings.theme === "light" ? "dark" : "light";
  const ThemeIcon = settings.theme === "light" ? Moon : Sun;
  const themeLabel = nextTheme === "dark" ? "Dark theme" : "Light theme";
  const Toggle = expanded ? PanelLeftClose : PanelLeftOpen;
  const toggleLabel = expanded ? "Collapse sidebar" : "Expand sidebar";
  const shortcut = paletteShortcut();

  return (
    <nav className={`sidebar${expanded ? " expanded" : ""}`} aria-label="Primary">
      <button
        type="button"
        className="sidebar-palette"
        aria-label="Quick jump"
        title={`Quick jump (${shortcut})`}
        onClick={onOpenPalette}
      >
        <Search size={16} strokeWidth={1.7} aria-hidden="true" />
        {expanded && (
          <>
            <span className="sidebar-label">Quick jump</span>
            <kbd>{shortcut}</kbd>
          </>
        )}
      </button>

      <hr className="sidebar-divider" />

      <div className="sidebar-groups">
        {sidebarGroups.map(group => (
          <fieldset key={group.label} className="sidebar-group" aria-label={group.label}>
            {expanded && (
              <div className="sidebar-group-label" aria-hidden="true">
                {group.label}
              </div>
            )}
            <div className="sidebar-group-items">
              {group.items.map(id => {
                const Icon = panelIcons[id];
                const indicator = panelIndicator(id, openPanels, activePanel);
                return (
                  <button
                    type="button"
                    key={id}
                    aria-label={titles[id]}
                    title={titles[id]}
                    data-panel={id}
                    data-state={indicator}
                    onClick={() => open(id)}
                  >
                    <Icon size={16} strokeWidth={1.7} aria-hidden="true" />
                    {expanded && <span className="sidebar-label">{titles[id]}</span>}
                  </button>
                );
              })}
            </div>
          </fieldset>
        ))}
      </div>

      <div className="sidebar-footer">
        <button
          type="button"
          className="sidebar-utility"
          aria-label="Deployment"
          title="Service setup & deployment"
          onClick={onOpenDeployment}
        >
          <HardDriveUpload size={16} strokeWidth={1.7} aria-hidden="true" />
          {expanded && <span className="sidebar-label">Deployment</span>}
        </button>
        <button
          type="button"
          className="sidebar-theme"
          aria-label={`Switch to ${themeLabel}`}
          title={`Switch to ${themeLabel}`}
          onClick={() => settings.onChange(nextTheme)}
        >
          <ThemeIcon size={16} strokeWidth={1.7} aria-hidden="true" />
          {expanded && <span className="sidebar-label">{themeLabel}</span>}
        </button>
        <Settings onOpen={settings.onOpen} expanded={expanded} />
        <button
          type="button"
          className="sidebar-toggle"
          aria-label={toggleLabel}
          title={toggleLabel}
          onClick={() => setExpanded(isOpen => !isOpen)}
        >
          <Toggle size={16} strokeWidth={1.7} aria-hidden="true" />
          {expanded && <span className="sidebar-label">Collapse</span>}
        </button>
      </div>
    </nav>
  );
}
