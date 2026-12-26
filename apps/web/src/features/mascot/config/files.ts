import * as code from "@gaia/mascot-player";
import type { MascotFiles } from "@shared/sign-in/mascot.types";
import { MASCOT_ANIMATION_URL, MASCOT_WASM_URL } from "./urls";

/** GAIA's animation and what plays it, for every GAIA on the web. */
export const MASCOT_FILES: MascotFiles = {
  animation: MASCOT_ANIMATION_URL,
  player: { code, wasm: MASCOT_WASM_URL },
};
