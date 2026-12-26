import {
  composeLook,
  PICTURE_SLOTS,
  type PictureSlot,
  pictureKey,
} from "@shared/mascot/composeLook";
import type { MascotLook } from "@shared/mascot/options";
import type { MascotHandle } from "@shared/sign-in/mascot.types";
import { pictureFor } from "./pictures";

/** Dresses one GAIA; answers whether the look went on. A look picked while another loads is the one that shows. */
export function createDresser(mascot: Pick<MascotHandle, "wear">) {
  const worn = new Map<PictureSlot, string>();
  let newest = 0;
  return async (look: MascotLook): Promise<boolean> => {
    const mine = ++newest;
    const composed = composeLook(look);
    const changed = PICTURE_SLOTS.filter(
      (slot) => worn.get(slot) !== pictureKey(composed, slot),
    );
    const pictures = await Promise.all(
      changed.map(
        async (slot) => [slot, await pictureFor(composed, slot)] as const,
      ),
    );
    if (mine !== newest) return false;
    mascot.wear(composed, new Map(pictures));
    for (const slot of changed) worn.set(slot, pictureKey(composed, slot));
    return true;
  };
}
