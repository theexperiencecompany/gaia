import type { MascotLook } from "@gaia/shared/mascot/options";
import Storage from "expo-sqlite/kv-store";
import { create } from "zustand";
import { OWN_ICON } from "./catalog";
import { closestIcon } from "./closest-icon";
import { type IconChanger, iconChanger } from "./icon-changer";

const MATCHES_KEY = "gaia.app-icon.matches";

interface AppIconState {
  /** Null while this version of the app cannot change its icon. */
  changer: IconChanger | null;
  /** The icon on the home screen, by its id in the catalogue. */
  icon: string;
  /** It follows the person's GAIA. On until they pick one themselves. */
  isMatching: boolean;
}

const iconOn = (changer: IconChanger | null) => changer?.current() ?? OWN_ICON;

export const useAppIconStore = create<AppIconState>(() => ({
  changer: iconChanger,
  icon: iconOn(iconChanger),
  isMatching: Storage.getItemSync(MATCHES_KEY) !== "no",
}));

async function change(id: string): Promise<void> {
  const { changer, icon } = useAppIconStore.getState();
  if (!changer || id === icon) return;
  await changer.change(id === OWN_ICON ? null : id);
  useAppIconStore.setState({ icon: iconOn(changer) });
}

function setMatching(isMatching: boolean): void {
  Storage.setItemSync(MATCHES_KEY, isMatching ? "yes" : "no");
  useAppIconStore.setState({ isMatching });
}

/** Puts an icon on the home screen, and keeps whether it follows their GAIA from now on. */
export async function saveIcon(id: string, isMatching: boolean): Promise<void> {
  await change(id);
  setMatching(isMatching);
}

/** Long enough for the wardrobe to close and their GAIA to be seen in what it wears now. */
const SEEN_MS = 1500;
let following: ReturnType<typeof setTimeout> | undefined;

/** Their GAIA was saved, so an icon that follows it changes too, once that has been seen. */
export function followGaia(look: MascotLook): void {
  clearTimeout(following);
  following = setTimeout(() => {
    if (!useAppIconStore.getState().isMatching) return;
    // It only follows: GAIA is saved, and the icon's own page still offers this one.
    change(closestIcon(look).id).catch((error: unknown) =>
      console.warn("[app-icon] did not follow:", error),
    );
  }, SEEN_MS);
}
