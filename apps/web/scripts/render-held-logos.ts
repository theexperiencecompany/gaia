/**
 * Draws each app's logo the way GAIA holds it up: by itself on nothing, with a soft shadow that
 * lifts it off GAIA's dark screen. The phone's player reads no SVG, so these are pictures.
 *
 * Run `pnpm --filter ./apps/web render-held-logos` after changing a logo; a test in
 * libs/shared/ts/src/mascot fails until it is done.
 */

import { createHash } from "node:crypto";
import { mkdir, readFile, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import sharp from "sharp";
import { INTEGRATION_LOGO_FILES } from "../../../libs/shared/ts/src/icons/integration-logos";
import { heldLogoPath } from "../../../libs/shared/ts/src/mascot/heldLogos";

const LOGOS = path.resolve(import.meta.dirname, "../public/images/icons");
const ART = path.resolve(
  import.meta.dirname,
  "../../../libs/shared/assets/mascot",
);
const SOURCES = path.join(ART, "apps/sources.json");

const PX = 340;
const SHADOW_PX = 16;
const LOGO_PX = PX - SHADOW_PX * 4;
const SHADOW = { r: 3, g: 17, b: 40 };
const SHADOW_ALPHA = 0.75;
/** What librsvg draws an SVG at when it is not told. */
const SVG_DPI = 72;
const SAMPLE_PX = 24;
const CLEAR = { r: 0, g: 0, b: 0, alpha: 0 };

/** The logo as large as fits, with an SVG drawn at that size rather than stretched to it. */
async function readLogo(file: Buffer): Promise<Buffer> {
  const {
    format,
    width = LOGO_PX,
    height = LOGO_PX,
  } = await sharp(file).metadata();
  const density =
    format === "svg"
      ? Math.ceil((SVG_DPI * LOGO_PX) / Math.max(width, height))
      : SVG_DPI;
  return sharp(file, { density })
    .resize(LOGO_PX, LOGO_PX, {
      fit: "contain",
      background: CLEAR,
    })
    .ensureAlpha()
    .png()
    .toBuffer();
}

/** Whether a logo is all black, drawn for light pages: GAIA's screen is dark. */
async function isBlack(logo: Buffer): Promise<boolean> {
  const data = await sharp(logo).resize(SAMPLE_PX, SAMPLE_PX).raw().toBuffer();
  let shown = 0;
  let black = 0;
  for (let i = 0; i < data.length; i += 4) {
    if (data[i + 3] < 128) continue;
    shown += 1;
    if (Math.max(data[i], data[i + 1], data[i + 2]) < 60) black += 1;
  }
  return shown > 0 && black / shown > 0.9;
}

async function draw(file: Buffer): Promise<Buffer> {
  const plain = await readLogo(file);
  const logo = (await isBlack(plain))
    ? await sharp(plain).negate({ alpha: false }).png().toBuffer()
    : plain;
  const edge = (PX - LOGO_PX) / 2;
  const alpha = await sharp(logo)
    .extractChannel("alpha")
    .extend({
      top: edge + SHADOW_PX / 4,
      bottom: edge - SHADOW_PX / 4,
      left: edge,
      right: edge,
      background: CLEAR,
    })
    .blur(SHADOW_PX / 2)
    .linear(SHADOW_ALPHA, 0)
    .toColourspace("b-w")
    .raw()
    .toBuffer();
  const shadow = await sharp({
    create: { width: PX, height: PX, channels: 3, background: SHADOW },
  })
    .joinChannel(alpha, { raw: { width: PX, height: PX, channels: 1 } })
    .png()
    .toBuffer();
  return sharp(shadow)
    .composite([{ input: logo, left: edge, top: edge }])
    .webp({ quality: 90, effort: 4 })
    .toBuffer();
}

async function main(): Promise<void> {
  await rm(path.dirname(SOURCES), { recursive: true, force: true });
  await mkdir(path.dirname(SOURCES), { recursive: true });
  const sources: Record<string, string> = {};
  for (const name of [...new Set(Object.values(INTEGRATION_LOGO_FILES))].sort(
    (a, b) => a.localeCompare(b, "en"),
  )) {
    const file = await readFile(path.join(LOGOS, name));
    sources[name] = createHash("sha256").update(file).digest("hex");
    const held = heldLogoPath(`/images/icons/${name}`);
    if (!held) throw new Error(`No place for the logo ${name}`);
    await writeFile(path.join(ART, held), await draw(file));
  }
  await writeFile(SOURCES, `${JSON.stringify(sources, null, 2)}\n`);
  console.log(`${Object.keys(sources).length} logos drawn`);
}

main().catch((error: unknown) => {
  console.error(error);
  process.exitCode = 1;
});
