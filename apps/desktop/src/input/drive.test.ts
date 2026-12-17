import { afterEach, expect, it, vi } from "vitest";
import { DriveInput } from "./drive";

afterEach(() => vi.useRealTimers());

it("rejects negative drive magnitudes and accepts a corrected key press", async () => {
  vi.useFakeTimers();
  const send = vi.fn(async () => true);
  const drive = new DriveInput(send, () => true);
  await drive.enable();
  drive.press("KeyW", false, -0.1, 0.2);
  drive.press("KeyQ", false, 0.1, -0.2);
  await vi.advanceTimersByTimeAsync(110);
  expect(send).toHaveBeenCalledTimes(1);
  drive.press("KeyQ", false, 0.1, 0.2);
  expect(send).toHaveBeenLastCalledWith("dog.velocity", { vx: 0, vy: 0, yaw: -0.2, ttl: 0.3 });
  drive.release("KeyQ");
});

it("waits for preparation and a fresh focused key press before driving", async () => {
  vi.useFakeTimers();
  const send = vi.fn(async () => true);
  const drive = new DriveInput(send, () => true);
  const ready = drive.enable();
  drive.press("KeyW", false, 0.1, 0.2);
  await ready;
  drive.press("KeyW", true, 0.1, 0.2);
  expect(send).toHaveBeenCalledTimes(1);
  drive.press("KeyW", false, 0.1, 0.2);
  await vi.advanceTimersByTimeAsync(110);
  expect(send).toHaveBeenLastCalledWith("dog.velocity", { vx: 0.1, vy: 0, yaw: 0, ttl: 0.3 });
  drive.release("KeyW");
  expect(send).toHaveBeenLastCalledWith("dog.end_drive", {});
  await vi.advanceTimersByTimeAsync(400);
  expect(send).toHaveBeenLastCalledWith("dog.end_drive", {});
});

it("ends held input on focus transfer and ignores repeats after return or reopening", async () => {
  vi.useFakeTimers();
  const send = vi.fn(async () => true);
  let focused = true;
  const drive = new DriveInput(send, () => focused);
  await drive.enable();
  drive.press("KeyA", false, 0.1, 0.2);
  focused = false;
  await vi.advanceTimersByTimeAsync(120);
  expect(send).toHaveBeenLastCalledWith("dog.end_drive", {});
  focused = true;
  drive.press("KeyA", true, 0.1, 0.2);
  drive.disable();
  new DriveInput(send, () => true).press("KeyD", false, 0.1, 0.2);
  expect(send).toHaveBeenLastCalledWith("dog.end_drive", {});
});

it("ignores text input focus and failed preparation", async () => {
  const send = vi.fn(async () => false);
  const drive = new DriveInput(send, () => false);
  expect(await drive.enable()).toBe(false);
  drive.press("KeyS", false, 0.1, 0.2);
  expect(send).toHaveBeenCalledTimes(1);
});
