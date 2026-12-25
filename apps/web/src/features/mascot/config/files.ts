import * as code from "@gaia/mascot-player";
import type { MascotFiles } from "@shared/sign-in/mascot.types";

/** GAIA's animation and what plays it, for every GAIA on the web. */
export const MASCOT_FILES: MascotFiles = {
  animation: new URL("@shared/sign-in/gaia.riv.gz", import.meta.url).href,
  player: {
    code,
    wasm: new URL("@gaia/mascot-player/player.wasm", import.meta.url).href,
  },
};
