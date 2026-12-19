import { expect, it } from "vitest";
import { panelIndicator, sidebarGroups } from "./sidebarGroups";

it("groups all 10 workspace sidebar panels into 4 sections without Connection or Deployment", () => {
  const flat = sidebarGroups.flatMap(g => g.items);
  expect(sidebarGroups.map(g => g.label)).toEqual(["Cameras", "Control", "Workflow", "Diagnostics"]);
  expect(new Set(flat).size).toBe(flat.length);
  expect(flat).toHaveLength(10);
  expect(flat).not.toContain("connection");
  expect(flat).not.toContain("deployment");
});

it("distinguishes active, open-in-background, and closed panel indicators", () => {
  const open = new Set(["wide", "logs"] as const);
  expect(panelIndicator("wide", open, "wide")).toBe("active");
  expect(panelIndicator("logs", open, "wide")).toBe("open");
  expect(panelIndicator("repl", open, "wide")).toBe("closed");
});
