import { describe, expect, it } from "vitest";
import { clampZoom, formatZoom, snapshotFilename, stepZoom } from "./cameraZoom";

describe("cameraZoom", () => {
  it("rounds zoom to nearest 0.5 before stepping by +0.5 or -0.5", () => {
    expect(stepZoom(1.3, 1)).toBe(2);
    expect(stepZoom(1.3, -1)).toBe(1);
    expect(stepZoom(1.2, 1)).toBe(1.5);
    expect(stepZoom(1.2, -1)).toBe(1);
    expect(stepZoom(2.0, 1)).toBe(2.5);
    expect(stepZoom(2.0, -1)).toBe(1.5);
    expect(stepZoom(7.9, 1)).toBe(8);
    expect(stepZoom(1.0, -1)).toBe(1);
  });

  it("clamps and formats arbitrary user zoom values cleanly", () => {
    expect(clampZoom(0.2)).toBe(1);
    expect(clampZoom(12)).toBe(8);
    expect(clampZoom(Number.NaN)).toBe(1);
    expect(formatZoom(1)).toBe("1.0");
    expect(formatZoom(1.75)).toBe("1.75");
  });

  it("builds timestamped snapshot filenames per camera stream", () => {
    const fixedDate = new Date(2026, 11, 19, 13, 5, 9);
    expect(snapshotFilename("wide", fixedDate)).toBe("Wide_2026-12-19_13-05-09.jpg");
    expect(snapshotFilename("armCamera", fixedDate)).toBe("Arm_2026-12-19_13-05-09.jpg");
    expect(snapshotFilename("rgb", fixedDate)).toBe("RealSense_2026-12-19_13-05-09.jpg");
    expect(snapshotFilename("depth", fixedDate)).toBe("Depth_2026-12-19_13-05-09.jpg");
  });
});
