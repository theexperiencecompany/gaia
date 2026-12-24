import {
  getAppIconSync,
  isSupported,
  setAppIcon,
} from "@howincodes/expo-dynamic-app-icon";

/** What the phone lets the app do with its own icon. */
export interface IconChanger {
  /** The icon on the home screen now, by the name it shipped under; null for the app's own. */
  current: () => string | null;
  /** Changes it, null for the app's own. iPhones say so with an alert of their own. */
  change: (icon: string | null) => Promise<void>;
}

const OWN = "DEFAULT";
// Native icon names take no hyphens; plugins/with-app-icons.js names them the same way.
const toNative = (icon: string) => icon.replaceAll("-", "_");
const fromNative = (name: string) => name.replaceAll("_", "-");

const native: IconChanger = {
  current: () => {
    const name = getAppIconSync();
    return name === OWN ? null : fromNative(name);
  },
  change: async (icon) => {
    await setAppIcon(icon === null ? null : toNative(icon));
  },
};

/** Null where the icon cannot change: on Android, and in a version built before it could. */
export const iconChanger: IconChanger | null = isSupported() ? native : null;
