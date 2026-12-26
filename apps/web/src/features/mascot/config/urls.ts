/** What a living GAIA is fetched from, kept apart from its player so a page can start on them before it. */
const ANIMATION = new URL("@shared/sign-in/gaia.riv.gz", import.meta.url).href;
/** Asks GAIA Cloud for it unpacked (worker/static-files.mjs); other hosts send the file as it is. */
export const MASCOT_ANIMATION_URL = `${ANIMATION}?unpacked`;
export const MASCOT_WASM_URL = new URL(
  "@gaia/mascot-player/player.wasm",
  import.meta.url,
).href;
