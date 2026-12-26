import { colourSettings } from "@gaia/shared/mascot/colourSettings";
import {
  type ComposedLook,
  composeLook,
  PICTURE_SLOTS,
  type PictureSlot,
  pictureKey,
} from "@gaia/shared/mascot/composeLook";
import type { MascotLook } from "@gaia/shared/mascot/options";
import type { MascotActivity } from "@gaia/shared/mascot/state";
import {
  type RiveFile,
  RiveFileFactory,
  type ViewModelInstance,
} from "@rive-app/react-native";
import { heldPicture, pictureFor } from "./pictures";

/** The names the animated file gives its parts. */
export const ARTBOARD = "GAIA";
export const STATE_MACHINE = "Mascot";
export const SETTINGS_MODEL = "Mascot";

let file: Promise<RiveFile> | null = null;

/** The animated file, read once and shared by every GAIA in the app. */
export function mascotFile(): Promise<RiveFile> {
  file ??= RiveFileFactory.fromSource(
    // Made by metro.config.js.
    require("../../../../generated/gaia.riv"),
    undefined,
  ).catch((error: unknown) => {
    file = null;
    throw error;
  });
  return file;
}

/** One living GAIA's settings. */
export interface MascotPlayer {
  /** Dress it; done once every picture is on. A look picked meanwhile is the one that shows. */
  setLook: (look: MascotLook) => Promise<void>;
  setActivity: (activity: MascotActivity) => void;
  /** Where to look, each from -1 to 1 away from its middle. */
  lookTowards: (x: number, y: number) => void;
}

/** Drive a GAIA by the settings of the animated file. */
export function createMascotPlayer(settings: ViewModelInstance): MascotPlayer {
  const setNumber = (name: string, value: number) =>
    settings.numberProperty(name)?.set(value);
  const setText = (name: string, value: string) =>
    settings.stringProperty(name)?.set(value);
  const setChoice = (name: string, value: string) =>
    settings.enumProperty(name)?.set(value);

  // So it is grumpy when it is woken at night.
  setNumber("hour", new Date().getHours());
  const worn = new Map<PictureSlot, string>();
  let newestLook = 0;
  let given = "";

  const paint = (look: ComposedLook) => {
    for (const [name, colour] of colourSettings(look))
      settings.colorProperty(name)?.set(colour);
    setNumber("bodySize", look.size);
    setNumber("hat", look.hasHat ? 1 : 0);
    setChoice("eyes", look.eyeStyle);
  };

  /** Put a picture in its hands, or empty them; one that fails to load is only not held. */
  const give = ({ app, dropped, paper }: MascotActivity) => {
    const giving = app ?? paper?.src ?? dropped ?? "";
    setNumber("heldSize", paper?.size ?? 0);
    setNumber("heldTurn", paper?.turns ?? 0);
    setText("heldMood", paper?.mood ?? "");
    if (giving === given) return;
    given = giving;
    // One paper is flipped straight to the next, never put away between them.
    if (!paper) setText("heldAs", "");
    if (!giving) return;
    heldPicture(giving)
      .then(async (picture) => {
        if (giving !== given) return;
        await settings.imageProperty("held")?.setValueAsync(picture);
        if (giving === given) setText("heldAs", app || paper ? "hold" : "drop");
      })
      .catch((error: unknown) =>
        console.error("[mascot] a picture did not load", error),
      );
  };

  return {
    setLook: async (look) => {
      const mine = ++newestLook;
      const composed = composeLook(look);
      const changed = PICTURE_SLOTS.filter(
        (slot) => worn.get(slot) !== pictureKey(composed, slot),
      );
      const pictures = await Promise.all(
        changed.map((slot) => pictureFor(composed, slot)),
      );
      if (mine !== newestLook) return;
      const putOn = changed.map((slot, index) => {
        worn.set(slot, pictureKey(composed, slot));
        return settings.imageProperty(slot)?.setValueAsync(pictures[index]);
      });
      await Promise.all(putOn);
      if (mine === newestLook) paint(composed);
    },
    setActivity: (activity) => {
      const { state, sky, date, sign, mood, pixels } = activity;
      if (sky) setChoice("weather", sky);
      setNumber("day", date?.day ?? 0);
      setText("month", date?.month ?? "");
      setChoice("state", state);
      setText("sign", sign ?? "");
      setText("face", pixels ?? "");
      setText("mood", mood ?? "");
      give(activity);
    },
    lookTowards: (x, y) => {
      setNumber("lookX", x);
      setNumber("lookY", y);
    },
  };
}
