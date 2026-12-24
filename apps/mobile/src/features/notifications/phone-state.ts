import {
  NEVER_OFFERED,
  type NotificationOffers,
} from "@gaia/shared/notifications/offer";
import * as SecureStore from "expo-secure-store";

/** What this phone remembers about one person's notifications here. */
export interface PhoneNotifications extends NotificationOffers {
  /** They switched this phone off in GAIA's settings, whatever the system allows. */
  isOff: boolean;
  /** The server has this phone down as one to notify. */
  isRegistered: boolean;
}

// One each, so someone who comes back to a shared phone is not asked all over again.
const keyOf = (userId: string) => `gaia.mobile.notifications.v1.${userId}`;

/** What the phone remembers for this person; a clean slate for one it does not know. */
export async function readPhoneState(
  userId: string,
): Promise<PhoneNotifications> {
  const raw = await SecureStore.getItemAsync(keyOf(userId));
  if (raw) return JSON.parse(raw) as PhoneNotifications;
  return { ...NEVER_OFFERED, isOff: false, isRegistered: false };
}

// One at a time, so two changes at once never drop each other.
let last: Promise<unknown> = Promise.resolve();

export function updatePhoneState(
  userId: string,
  change: (state: PhoneNotifications) => Partial<PhoneNotifications>,
): Promise<void> {
  const next = last.then(async () => {
    const state = await readPhoneState(userId);
    await SecureStore.setItemAsync(
      keyOf(userId),
      JSON.stringify({ ...state, ...change(state) }),
    );
  });
  last = next.catch(() => undefined);
  return next;
}
