#!/usr/bin/env node
/**
 * Make the light version of the glow wallpapers: blue light painted on black.
 *
 * A pixel's brightest channel is how much light it holds, so that becomes its opacity and
 * the black goes away; over black the result is the original again, over an off-white page
 * it is the same light. The sources are compressed 8-bit, so the glow is smoothed first (it has
 * no edges to lose), or the lifted shadows would show the compression's blocks.
 * Run it after changing a source: node scripts/generate-light-glows.mjs
 */
import path from "node:path";
import sharp from "sharp";

const DIR = path.resolve(import.meta.dirname, "../public/images/wallpapers");
/** A blur holds no detail to lose, and a browser without AVIF or WebP gets a PNG. */
const WIDTH = 768;
const GLOWS = [
  { source: "bands_gradient_1.webp", smooth: 24 },
  { source: "bands_gradient_black.png", smooth: 24 },
  { source: "subtle_glow_deep_blues.webp", smooth: 60 },
];

for (const { source, smooth } of GLOWS) {
  const { data, info } = await sharp(path.join(DIR, source))
    .pipelineColourspace("rgb16")
    .removeAlpha()
    .toColourspace("rgb16")
    .blur(smooth)
    .raw({ depth: "ushort" })
    .toBuffer({ resolveWithObject: true });
  const light = new Uint16Array(data.buffer, data.byteOffset, data.length / 2);
  const out = Buffer.alloc(info.width * info.height * 4);
  for (let i = 0, o = 0; i < light.length; i += 3, o += 4) {
    const peak = Math.max(light[i], light[i + 1], light[i + 2]);
    for (let c = 0; c < 3; c += 1) out[o + c] = peak ? Math.round((light[i + c] / peak) * 255) : 255;
    out[o + 3] = Math.round((peak / 65535) * 255);
  }
  const name = `${path.parse(source).name}_light.webp`;
  await sharp(out, { raw: { width: info.width, height: info.height, channels: 4 } })
    .resize(WIDTH)
    .webp({ quality: 100, alphaQuality: 100 })
    .toFile(path.join(DIR, name));
  console.log(name);
}
