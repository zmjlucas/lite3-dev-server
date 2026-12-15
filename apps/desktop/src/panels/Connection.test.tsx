import { expect, it } from "vitest";
import { emptyState, permissions, sessionLabel } from "../session";
import { readLayout } from "../workspace/layouts";

it("keeps the active profile while Studio owns control or loses its link", () => {
  const owner = { ...emptyState, connected: true, controlling: true };
  expect(permissions(owner).canEdit).toBe(false);
  expect(permissions({ ...owner, connected: false }).canEdit).toBe(false);
  expect(permissions(emptyState).canEdit).toBe(true);
});

it("leaves control inactive after a control panel is imported", () => {
  const layout = readLayout(JSON.stringify({
    schema: 1, preset: "Control", controlling: true,
    main: { left: 0, top: 0, width: 1200, height: 700 },
    dock: { grid: { width: 500, height: 500, orientation: "HORIZONTAL",
      root: { type: "branch", data: [{ type: "leaf", data: { id: "1", views: ["dogControl"] } }] } } },
  }));
  expect(layout).not.toHaveProperty("controlling");
  expect(layout.dock.panels.dogControl.params).toBeUndefined();
});

it("keeps normal control unavailable on a mismatched service or another owner's lease", () => {
  const status = { dog: { phase: "disarmed" }, mode: "hardware" };
  const viewer = { ...emptyState, connected: true, status };
  expect(permissions(viewer).canAcquire).toBe(false);
  expect(sessionLabel(viewer)).toBe("Control unavailable");
  const compatible = { ...viewer, controlCompatible: true };
  expect(permissions(compatible).canAcquire).toBe(true);
  const observer = permissions({ ...compatible, status: { ...status, lease_active: true } });
  expect(observer.canAcquire).toBe(false);
  expect(observer.canReset).toBe(false);
  expect(observer.canSample).toBe(false);
  expect(observer.live).toBe(true);
});

it("asks before ending a session with edits, a recording or an active lease", () => {
  const edited = { ...emptyState, modified: true };
  expect(permissions(edited).confirmQuit).toBe(true);
  expect(permissions({ ...edited, modified: false }).confirmQuit).toBe(false);
  expect(permissions({ ...emptyState, recording: "teaching" }).confirmQuit).toBe(true);
  expect(permissions({ ...emptyState, controlling: true }).confirmQuit).toBe(true);
});
