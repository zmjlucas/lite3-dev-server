import type { DockviewTheme } from "dockview";

export type Theme = "light" | "dark";
export const themeKey = "lite3.theme";

export function readTheme(): Theme {
  return localStorage.getItem(themeKey) === "dark" ? "dark" : "light";
}

export function dockviewTheme(theme: Theme): DockviewTheme {
  return { name: "Studio", className: `dockview-theme-${theme}`, gap: 3, colorScheme: theme };
}

export function applyTheme(doc: Document, theme: Theme) {
  doc.documentElement.dataset.theme = theme;
  // Dockview copies the theme class when it opens a window. Later updates affect only the main grid.
  const classes = doc.getElementById("dv-popout-window")?.classList;
  classes?.toggle("dockview-theme-light", theme === "light");
  classes?.toggle("dockview-theme-dark", theme === "dark");
}
