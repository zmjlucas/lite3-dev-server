import { expect, it } from "vitest";
import { Orientation } from "dockview";
import { adaptLayout, readLayout, type WorkspaceLayout } from "./layouts";

const laptop = { left: 0, top: 24, width: 1440, height: 876 };
const second = { left: -1920, top: 0, width: 1920, height: 1080 };
const original: WorkspaceLayout = {
  schema: 1,
  preset: "Monitor",
  main: { left: 30, top: 50, width: 1200, height: 760 },
  dock: {
    grid: {
      orientation: Orientation.HORIZONTAL, width: 1200, height: 660,
      root: { type: "branch", data: [
        { type: "leaf", size: 1200, data: { id: "1", views: ["dogStatus"] } },
      ] },
    },
    panels: { wide: { id: "wide" }, dogStatus: { id: "dogStatus" } },
    popoutGroups: [{
      data: { id: "2", views: ["wide"] },
      position: { left: -1800, top: 44, width: 1600, height: 980 },
    }],
  },
};

it("recovers the detached tab on the laptop and preserves its second-display position", () => {
  const before = structuredClone(original);
  const restored = adaptLayout(original, [laptop]);
  const child = restored.dock.popoutGroups![0].position!;
  expect(child.left).toBeGreaterThanOrEqual(laptop.left);
  expect(child.top).toBeGreaterThanOrEqual(laptop.top);
  expect(child.left + child.width).toBeLessThanOrEqual(laptop.left + laptop.width);
  expect(restored.main).toEqual(original.main);
  expect(original).toEqual(before);
  expect(adaptLayout(original, [laptop, second])).toEqual(before);
});

it("brings an offscreen title bar back into the work area", () => {
  const layout = { ...original, main: { ...original.main, top: -100 } };
  expect(adaptLayout(layout, [laptop]).main.top).toBeGreaterThanOrEqual(laptop.top);
});

it("imports only known visual state and keeps more than one view of a camera", () => {
  const input = structuredClone(original);
  input.dock.popoutGroups![0].data!.views.push("wide-2");
  input.dock.panels["wide-2"] = { id: "wide-2", params: { active: true } };
  input.dock.popoutGroups![0].url = "https://example.com";
  const layout = readLayout(JSON.stringify({ ...input, control: true }));
  expect(Object.keys(layout.dock.panels)).toContain("wide-2");
  expect(layout.dock.panels["wide-2"]).toHaveProperty("contentComponent", "wide");
  expect(layout.dock.panels["wide-2"].params).toBeUndefined();
  expect(layout.dock.popoutGroups![0].url).toBeUndefined();
  expect(layout).not.toHaveProperty("control");
});

it("rejects unsupported files before modifying the workspace", () => {
  expect(() => readLayout('{"schema":4}')).toThrow();
  const layout = structuredClone(original);
  layout.dock.popoutGroups![0].data!.views = ["dogStatus"];
  expect(() => readLayout(JSON.stringify(layout))).toThrow();
});

it("restores only camera display options for each camera tab", () => {
  const views = { wide: { source: "front", zoom: 2.5, enabled: true }, dogStatus: { source: "other", zoom: 1 } };
  const saved = readLayout(JSON.stringify({ ...original, views }));
  expect(saved.views).toEqual({ wide: { source: "front", zoom: 2.5 } });
  views.wide.zoom = 0;
  expect(() => readLayout(JSON.stringify({ ...original, views }))).toThrow();
});
