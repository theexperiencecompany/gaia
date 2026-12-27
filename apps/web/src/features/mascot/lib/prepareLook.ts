import { composeLook, PICTURE_SLOTS } from "@shared/mascot/composeLook";
import type { MascotLook } from "@shared/mascot/options";
import { readyMascot } from "@shared/sign-in/mascot";
import { MASCOT_FILES } from "@/features/mascot/config/files";
import { pictureFor } from "./pictures";

/** Start the player GAIA is brought to life with, ahead of the GAIA. */
export const startPlayer = () => readyMascot(MASCOT_FILES);

/** Have a look's pictures ready for GAIA to put on, before it is picked. */
export async function prepareLook(look: MascotLook): Promise<void> {
  // Pictures are unpacked by the player, which has to be there first.
  await startPlayer();
  const composed = composeLook(look);
  await Promise.all(PICTURE_SLOTS.map((slot) => pictureFor(composed, slot)));
}
