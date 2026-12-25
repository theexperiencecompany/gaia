import type {
  HandsFullActivity,
  MascotHandle,
} from "@shared/sign-in/mascot.types";
import { appLogo, paperPicture } from "./handPictures";

/** Fills one GAIA's hands with what it works with. What is given while another picture loads is the one it holds. */
export function createHands(mascot: Pick<MascotHandle, "grip" | "give">) {
  let given = "";
  return async ({ app, paper }: HandsFullActivity): Promise<void> => {
    mascot.grip({
      size: paper?.size ?? 0,
      turns: paper?.turns ?? 0,
      mood: paper?.mood ?? "",
    });
    const giving = app ?? paper?.src ?? "";
    if (giving === given) return;
    given = giving;
    // One paper is flipped straight to the next, never put away between them.
    if (!paper) mascot.give(null);
    if (!giving) return;
    const picture = await (app ? appLogo(app) : paperPicture(giving));
    if (giving === given) mascot.give(picture);
  };
}
