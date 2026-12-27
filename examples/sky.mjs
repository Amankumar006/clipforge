// Emit six seconds of original RGB video to FFmpeg. No canvas or assets required.
import { writeSync } from 'node:fs';

const width = 960;
const height = 540;
const horizon = 376;
const pixels = Buffer.alloc(width * height * 3);
const clamp = (x) => Math.max(0, Math.min(1, x));
const mix = (a, b, t) => a.map((v, i) => v + (b[i] - v) * clamp(t));
const hash = (i) => (Math.sin(i * 63.72 + 11) * 25731.31 % 1 + 1) % 1;

function paint(x, y, [r, g, b]) {
  const offset = (width * y + x) * 3;
  pixels[offset] = r;
  pixels[offset + 1] = g;
  pixels[offset + 2] = b;
}

function ridge(x, layer, t) {
  const u = x + t * (15 + 17 * layer) + 130 * layer;
  let elevation = 0;
  for (let span = 160; span >= 2; span /= 2) {
    const k = Math.floor(u / span);
    const fraction = u / span - k;
    elevation += span * (hash(k) * (1 - fraction) + hash(k + 1) * fraction);
  }
  const valley = Math.abs(x - 480) / 480;
  return Math.floor(315 + layer * 28 - elevation * 0.34 - valley * (80 + 15 * layer));
}

const mountains = [[150, 69, 120], [88, 48, 103], [46, 33, 75], [16, 17, 43]];
for (let frame = 0; frame < 144; frame++) {
  const t = frame / 24;
  const sun = 207 - t * 13;
  const moon = 480 + (t - 3) * 47;
  const eclipse = Math.exp(-((t - 3) ** 2) * 2);
  for (let y = 0; y < horizon; y++) {
    const sky = mix([11, 12, 39], [128, 67, 150], y / 220);
    const dusk = mix(sky, [255, 136, 90], (y - 144) / 160);
    const base = mix(dusk, [26, 20, 64], eclipse * 0.8);
    for (let x = 0; x < width; x++) {
      const r = Math.sqrt((x - 480) ** 2 + (y - sun) ** 2);
      const m = Math.sqrt((x - moon) ** 2 + (y - sun + 2) ** 2);
      const halo = Math.exp(-Math.abs(r - 74) / 42);
      let color = mix(base, [255, 167, 91], halo);
      if (r < 74) color = mix([255, 253, 215], [255, 161, 77], (y - sun + 74) / 148);
      if (m < 71) color = mix([13, 11, 40], [73, 28, 72], (m / 71) ** 8);
      paint(x, y, color);
    }
  }
  for (let i = 0; i < 350; i++) {
    const x = Math.floor(hash(i) * width);
    const y = Math.floor(hash(i + 351) * 235);
    if (Math.hypot(x - moon, y - sun + 2) < 72 || Math.hypot(x - 480, y - sun) < 75) continue;
    const light = 0.6 + 0.35 * Math.sin(i + t * 3);
    const color = [245 * light, 230 * light, 255 * light];
    paint(x, y, color);
    if (i % 9 === 0 && x > 0) paint(x - 1, y, color);
  }
  for (let x = 0; x < width; x++) {
    mountains.forEach((color, layer) => {
      for (let y = ridge(x, layer, t); y < horizon; y++) paint(x, y, color);
    });
  }
  // Reflect the moving ridges and sky with increasingly wide ripples.
  for (let y = horizon; y < height; y++) {
    const d = y - horizon;
    const shift = (6 + d * 0.18) * Math.sin(t * 4 + hash(y) * 60);
    const row = Math.floor(horizon - 1 - 1.55 * d - Math.abs(shift) / 3);
    for (let x = 0; x < width; x++) {
      const column = Math.max(0, Math.min(width - 1, Math.floor(x + shift)));
      const k = (row * width + column) * 3;
      const reflection = [pixels[k], pixels[k + 1], pixels[k + 2]];
      paint(x, y, mix(reflection, [10, 12, 35], 0.27 + d / 360));
    }
  }
  let sent = 0;
  while (sent < pixels.length) sent += writeSync(1, pixels, sent, pixels.length - sent);
}
