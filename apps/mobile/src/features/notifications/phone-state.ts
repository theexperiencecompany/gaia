import * as SecureStore from "expo-secure-store";

const STATE_KEY = "gaia.mobile.notifications.v1";

/** What this phone remembers about one person's notifications here. */
export interface PhoneNotifications {
  userId: string;
  /** They switched this phone off in GAIA's settings, whatever the system allows. */
  isOff: boolean;
  /** The server has this phone down as one to notify. */
  isRegistered: boolean;
  /** When GAIA last offered them, and how often: twice at most. */
  offers: number;
  offeredAt: string | null;
}

/** What the phone remembers for this person; a clean slate for one it does not know. */
export async function readPhoneState(
  userId: string,
): Promise<PhoneNotifications> {
  const raw = await SecureStore.getItemAsync(STATE_KEY);
  const saved = raw ? (JSON.parse(raw) as PhoneNotifications) : null;
  if (saved?.userId === userId) return saved;
  return {
    userId,
    isOff: false,
    isRegistered: false,
    offers: 0,
    offeredAt: null,
  };
}

export async function updatePhoneState(
  userId: string,
  change: Partial<Omit<PhoneNotifications, "userId">>,
): Promise<void> {
  const state = { ...(await readPhoneState(userId)), ...change };
  await SecureStore.setItemAsync(STATE_KEY, JSON.stringify(state));
}
