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

/** An icon of their own choice, which stays whatever their GAIA wears. */
export async function pickIcon(id: string): Promise<void> {
  await change(id);
  setMatching(false);
}

/** Has the icon follow their GAIA, or leaves it as it is now. */
export async function matchMyGaia(
  isMatching: boolean,
  look: MascotLook,
): Promise<void> {
  if (isMatching) await change(closestIcon(look).id);
  setMatching(isMatching);
}

/** Their GAIA looks different now, so an icon that follows it does too. */
export async function followGaia(look: MascotLook): Promise<void> {
  if (useAppIconStore.getState().isMatching) await change(closestIcon(look).id);
}
