/** What a living GAIA needs, kept apart from the player so a page can fetch both before it. */
export const MASCOT_FILE_URL = new URL(
  "../assets/gaia-mascot.riv",
  import.meta.url,
).href;
export const RIVE_WASM_URL = new URL(
  "@rive-app/webgl2/rive.wasm",
  import.meta.url,
).href;
