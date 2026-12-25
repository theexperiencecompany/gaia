import * as SecureStore from "expo-secure-store";
import { Uniwind } from "uniwind";
import { create } from "zustand";

/** What the user picked: a theme, or whatever the phone is set to. */
export type ThemePreference = "system" | "light" | "dark";

const STORAGE_KEY = "gaia.mobile.theme.v1";

/** Read in the same tick, before the first screen draws, so a light app never flashes dark. */
function storedPreference(): ThemePreference {
  const stored = SecureStore.getItem(STORAGE_KEY);
  return stored === "light" || stored === "dark" ? stored : "system";
}

const useThemeStore = create<{ preference: ThemePreference }>(() => ({
  preference: storedPreference(),
}));

Uniwind.setTheme(useThemeStore.getState().preference);

export const useThemePreference = (): ThemePreference =>
  useThemeStore((state) => state.preference);

/** Switch the app now and remember the choice on this phone. */
export async function setThemePreference(
  preference: ThemePreference,
): Promise<void> {
  useThemeStore.setState({ preference });
  Uniwind.setTheme(preference);
  await SecureStore.setItemAsync(STORAGE_KEY, preference);
}
