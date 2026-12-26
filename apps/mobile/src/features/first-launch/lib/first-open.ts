import Storage from "expo-sqlite/kv-store";

/** Kept with the app's own files, so it goes with them when the app is deleted. */
const KEY = "gaia.first-launch.seen";

/** Whether GAIA was opened on this phone before. */
export const wasOpenedBefore = (): boolean => Storage.getItemSync(KEY) !== null;

export const markOpened = (): void => Storage.setItemSync(KEY, "1");
