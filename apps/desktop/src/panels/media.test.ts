import { expect, it } from "vitest";
import { unpack } from "./media";

it("decodes an unaligned little-endian Z16 plane and leaves missing samples unknown", () => {
  const bytes = Uint8Array.of(3, 0, 0, 0, 0xff, 0xd8, 0xff, 0xe8, 3, 0, 0);
  const decoded = unpack(bytes.buffer, 2, 1, 0.001);
  expect(decoded.distance(0, 0)).toBe(1);
  expect(decoded.distance(1, 0)).toBeUndefined();
  expect(decoded.image.byteLength).toBe(3);
});

it("keeps the RGB data usable across a missing depth sample", () => {
  const decoded = unpack(Uint8Array.of(1, 0, 0, 0, 5).buffer, 2, 2, 0.001);
  expect(decoded.image[0]).toBe(5);
  expect(decoded.distance(0, 0)).toBeUndefined();
});
