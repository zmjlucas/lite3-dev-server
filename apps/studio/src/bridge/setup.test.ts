import { beforeEach, expect, it, vi } from "vitest";
import { defaultProfile } from "../session";
import { call } from "./client";
import { verifyRoute } from "./setup";

vi.mock("./client", () => ({ call: vi.fn() }));
const worker = vi.mocked(call);
beforeEach(() => worker.mockReset());

it("opens a direct viewer without OpenSSH and explains missing tools on first deployment", async () => {
  const direct = { ...defaultProfile, direct: true };
  const ask = vi.fn();
  await expect(verifyRoute(direct, undefined, false, ask)).resolves.toBe(true);
  expect(worker).not.toHaveBeenCalled();
  worker.mockResolvedValueOnce({ verified: false, missing_tools: ["scp"] });
  await expect(verifyRoute(direct, undefined, true, ask)).rejects.toThrow("Missing scp");
  expect(ask).not.toHaveBeenCalled();
});

it("requires operator approval for each new hop", async () => {
  const profile = { ...defaultProfile, jump: "gateway" };
  const gateway = { host: "gateway", fingerprint: "key-a", verified: false, missing_tools: [] };
  const robot = { ...gateway, host: "robot", fingerprint: "key-b" };
  const ask = vi.fn().mockResolvedValueOnce(true).mockResolvedValueOnce(false);
  worker.mockResolvedValueOnce(gateway).mockResolvedValueOnce(robot);
  await expect(verifyRoute(profile, undefined, true, ask)).resolves.toBe(false);
  expect(worker).toHaveBeenCalledTimes(2);
  expect(worker).toHaveBeenLastCalledWith("ssh_setup", expect.objectContaining({ approved: gateway }));
  expect(ask).toHaveBeenLastCalledWith(robot);
  worker.mockResolvedValueOnce(robot).mockResolvedValueOnce({ verified: true });
  await expect(verifyRoute(profile, undefined, true, async () => true)).resolves.toBe(true);
  expect(worker).toHaveBeenLastCalledWith("ssh_setup", expect.objectContaining({ approved: robot }));
});
