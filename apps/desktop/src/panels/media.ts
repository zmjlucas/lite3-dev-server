// The worker sends a little-endian JPEG byte count, JPEG, then optional Z16.
// A JPEG can end at an odd byte offset, so use DataView for depth reads.
export function unpack(bytes: ArrayBuffer, width: number, height: number, scale: number) {
  const data = new DataView(bytes);
  const size = data.getUint32(0, true);
  const offset = size + 4;
  const image = new Uint8Array(bytes, 4, size);
  const hasDepth = width > 0 && height > 0 && scale > 0 && bytes.byteLength === offset + width * height * 2;
  function distance(x: number, y: number) {
    if (!hasDepth || x < 0 || x >= width || y < 0 || y >= height) return;
    return data.getUint16(offset + (y * width + x) * 2, true) * scale || undefined;
  }
  return { image, hasDepth, width, height, distance };
}

export function paintDepth(sample: ReturnType<typeof unpack>, destination: ImageData) {
  const pixels = destination.data;
  for (let y = 0, i = 0; y < sample.height; y++) {
    for (let x = 0; x < sample.width; x++, i += 4) {
      const meters = sample.distance(x, y);
      if (!meters) {
        pixels[i + 3] = 0;
        continue;
      }
      const t = Math.min(meters / 5, 1);
      pixels[i] = 252 - 410 * t;
      pixels[i + 1] = 232 - 208 * t * t;
      pixels[i + 2] = 80 + 135 * Math.sin(t * Math.PI);
      pixels[i + 3] = 255;
    }
  }
}
