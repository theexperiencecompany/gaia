/** What the phone lets the app do with its own icon. */
export interface IconChanger {
  /** The icon on the home screen now, by the name it shipped under; null for the app's own. */
  current: () => string | null;
  /** Changes it, null for the app's own. iPhones say so with an alert of their own. */
  change: (icon: string | null) => Promise<void>;
}

/**
 * Nothing in this version of the app: the icons and the call that changes them are native code,
 * which only a new version from the store can bring.
 */
export const iconChanger: IconChanger | null = null;
