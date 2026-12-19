import { afterEach, expect, it, vi } from "vitest";
import { applyTheme, dockviewTheme, readTheme, themeKey } from "./theme";

afterEach(() => { vi.unstubAllGlobals(); });

it("restores the local choice separately from the saved layout", () => {
  const saved = new Map([["lite3.workspace", '{"theme":"dark"}']]);
  vi.stubGlobal("localStorage", { getItem: (key: string) => saved.get(key) ?? null });
  expect(readTheme()).toBe("light");
  saved.set(themeKey, "dark");
  expect(readTheme()).toBe("dark");
  saved.set(themeKey, "unknown");
  expect(readTheme()).toBe("light");
});

it("keeps a detached window and its Dockview tabs in sync on repeated changes", () => {
  const classes = new Set(["dv-popout-window", "dockview-theme-light"]);
  const panel = { classList: { toggle(name: string, enabled: boolean) {
    if (enabled) classes.add(name);
    else classes.delete(name);
  } } };
  const doc = {
    documentElement: { dataset: {} },
    getElementById: (id: string) => id === "dv-popout-window" ? panel : null,
  } as unknown as Document;

  for (const theme of ["dark", "dark", "light"] as const) {
    applyTheme(doc, theme);
    expect(doc.documentElement.dataset.theme).toBe(theme);
    expect(classes).toEqual(new Set(["dv-popout-window", dockviewTheme(theme).className]));
  }
});

it("uses tight 3px Premiere-style gutters for both Light and Dark Dockview themes", () => {
  expect(dockviewTheme("light")).toMatchObject({ className: "dockview-theme-light", gap: 3, colorScheme: "light" });
  expect(dockviewTheme("dark")).toMatchObject({ className: "dockview-theme-dark", gap: 3, colorScheme: "dark" });
});
