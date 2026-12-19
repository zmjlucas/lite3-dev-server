export type CameraId = "wide" | "armCamera" | "rgb" | "depth";

export const MIN_ZOOM = 1;
export const MAX_ZOOM = 8;

const snapshotPrefix: Record<CameraId, string> = {
  wide: "Wide",
  armCamera: "Arm",
  rgb: "RealSense",
  depth: "Depth",
};

export function clampZoom(value: number): number {
  if (!Number.isFinite(value)) return MIN_ZOOM;
  return Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Math.round(value * 100) / 100));
}

/** Round to nearest 0.5 first, then apply ±0.5 step. */
export function stepZoom(current: number, direction: 1 | -1): number {
  const snapped = Math.round(clampZoom(current) * 2) / 2;
  return clampZoom(snapped + direction * 0.5);
}

export function formatZoom(value: number): string {
  const clamped = clampZoom(value);
  return Number.isInteger(clamped * 10) ? clamped.toFixed(1) : clamped.toFixed(2);
}

export function snapshotFilename(id: CameraId, now = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  const date = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  const time = `${pad(now.getHours())}-${pad(now.getMinutes())}-${pad(now.getSeconds())}`;
  return `${snapshotPrefix[id]}_${date}_${time}.jpg`;
}
