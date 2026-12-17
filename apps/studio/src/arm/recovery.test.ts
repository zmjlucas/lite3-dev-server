import { afterEach, expect, it, vi } from "vitest";
import { defaultProfile, emptyState } from "../session";
import { defaultsKey, initialOptions, motionOptions, optionError, readOptions } from "./options";
import { armBlock, differences } from "./recovery";

const status = {
  mode: "hardware", lease_active: true, capabilities: { arm: true }, dog: { phase: "disarmed" },
  arm: { motion_enabled: true, hardware_operation: { phase: "failed" }, cached_feedback: { fresh: false, moving: true } },
};
const active = { ...emptyState, connected: true, controlling: true, controlCompatible: true, status };

afterEach(() => vi.unstubAllGlobals());

it("identifies every joint outside the recorded tolerance and includes the boundary", () => {
  const rows = differences({
    id: "miss", phase: "failed", tolerance: 5, target: { shoulder: -80, elbow: 40, base: 0 },
    measured: { shoulder: -87.54, elbow: 46, base: 5 },
  });
  expect(rows.filter(row => row.outside).map(row => row.joint)).toEqual(["shoulder", "elbow"]);
  expect(rows[0].error).toBeCloseTo(7.54);
});

it("allows a new request after terminal outcomes with stale display data unless the profile requires it", () => {
  for (const phase of ["failed", "completed", "cancelled", "timed_out", "commanded_unverified"]) {
    const arm = { ...status.arm, hardware_operation: { phase } };
    expect(armBlock({ ...active, status: { ...status, arm } })).toBe("");
  }
  const profile = { ...defaultProfile, constraints: { fresh_arm: true } };
  expect(armBlock({ ...active, profile })).toMatch(/fresh feedback/);
  const arm = { ...status.arm, cached_feedback: { fresh: true } };
  expect(armBlock({ ...active, profile, status: { ...status, arm } })).toBe("");
});

it("explains the next action for a viewer, a pending command, a stop and a gateway fault", () => {
  const viewer = { ...active, controlling: false };
  expect(armBlock({ ...viewer, status: { ...status, owner: "script" } })).toContain("script");
  expect(armBlock({ ...viewer, status: { ...status, lease_active: false } })).toContain("Take control");
  expect(armBlock({ ...active, pendingArm: true })).toContain("Check operation");
  expect(armBlock({ ...active, status: { ...status, estop: true } })).toMatch(/stop/);
  const arm = { ...status.arm, reconnect_required: true };
  expect(armBlock({ ...active, status: { ...status, arm } })).toContain("Reconnect arm");
});

it("uses saved values per motion type and honors a zero tolerance override", () => {
  const global = { ...initialOptions, tolerance: 11, timeout: 9, acceleration: 7, speed: 19, jogSpeed: 3, interpolation: "quintic" };
  vi.stubGlobal("localStorage", { getItem: (key: string) => key === defaultsKey ? JSON.stringify(global) : null });
  const settings = readOptions();
  expect(motionOptions("arm.move_to", settings)).toMatchObject({
    tolerance: 11, speed: 19, timeout: 9, acceleration: 7, interpolation: "quintic",
  });
  expect(motionOptions("arm.jog", { ...settings, tolerance: 0 })).toEqual({
    tolerance: 0, speed: 3, acceleration: 7, timeout: 9,
  });
  expect(optionError({ ...settings, speed: 360 })).toMatch(/speed/);
  expect(optionError({ ...settings, tolerance: 0 })).toBe("");
});
