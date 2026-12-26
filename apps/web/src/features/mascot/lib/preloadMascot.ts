import { preload } from "react-dom";
import { MASCOT_ANIMATION_URL, MASCOT_WASM_URL } from "../config/urls";

/** Start on the animation, most of GAIA's weight, with the page, behind what the page needs first. */
export function preloadMascot() {
  for (const url of [MASCOT_ANIMATION_URL, MASCOT_WASM_URL])
    preload(url, {
      as: "fetch",
      crossOrigin: "anonymous",
      fetchPriority: "low",
    });
}
