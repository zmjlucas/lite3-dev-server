import { afterEach, expect, it, vi } from "vitest";
import { defaultProfile, emptyState, permissions, preferredProfile, rememberProfile, sessionLabel, viewerRequest } from "../session";
import { readLayout } from "../workspace/layouts";

afterEach(() => vi.unstubAllGlobals());

it("restores the selected profile with its latest address and leaves the password out of storage", () => {
  const storage = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
  });
  const first = { ...defaultProfile, host: "first.local" };
  const second = { ...first, name: "Lab", host: "lab.local" };
  expect(preferredProfile([first, second])).toBe(first);
  const request = viewerRequest(second, "one-time");
  rememberProfile(request.profile);
  expect([...storage.values()]).toEqual([second.name]);
  const updated = { ...second, host: "new.local" };
  expect(preferredProfile([first, updated])).toBe(updated);
  expect(preferredProfile([first])).toBe(defaultProfile);
  rememberProfile();
  expect(preferredProfile([first, second])).toBe(defaultProfile);
});

it("limits the default SSH password to the standard route and accepts a manual override", () => {
  expect(viewerRequest(defaultProfile).password).toBeTruthy();
  expect(viewerRequest(defaultProfile, "one-time").password).toBe("one-time");
  for (const route of [{ direct: true }, { url: "http://example.local" }, { host: "lab.local" }, { jump: "gateway" }]) {
    expect(viewerRequest({ ...defaultProfile, ...route }).password).toBeUndefined();
  }
});

it("keeps the live session during a status outage and restores the viewer on the next sample", () => {
  const stalled = { ...emptyState, connected: true, controlCompatible: true, error: "Timed out" };
  expect(permissions(stalled)).toMatchObject({ live: true, interrupted: true, canAcquire: false, canSample: false });
  expect(sessionLabel(stalled)).toBe("Connection interrupted");
  const recovered = { ...stalled, error: undefined, status: { mode: "hardware", dog: { phase: "disarmed" } } };
  expect(permissions(recovered)).toMatchObject({ interrupted: false, canAcquire: true });
  expect(sessionLabel(recovered)).toBe("Viewing");
  expect(sessionLabel({ ...stalled, connected: false, reviewing: true })).toBe("Playback");
});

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
