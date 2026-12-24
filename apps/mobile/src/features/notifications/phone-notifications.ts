import type { PushPermission } from "@gaia/shared/notifications/offer";
import { settingsKeys } from "@gaia/shared/settings";
import Constants from "expo-constants";
import * as Notifications from "expo-notifications";
import { create } from "zustand";
import { api } from "@/lib/api";
import { getDeviceInfo } from "@/lib/device-info";
import { queryClient } from "@/lib/query-client";
import { currentSession, isSamePerson, useSessionStore } from "@/lib/session";
import { readPhoneState, updatePhoneState } from "./phone-state";
import { describeNotifications } from "./system";

interface PhoneNotificationsState {
  /** What the system allows; null until it was asked. */
  permission: PushPermission | null;
  /** The person's own switch for this phone. */
  isOff: boolean;
}

export const usePhoneNotificationsStore = create<PhoneNotificationsState>(
  () => ({ permission: null, isOff: false }),
);

export function permissionOf({
  granted,
  canAskAgain,
}: Notifications.NotificationPermissionsStatus): PushPermission {
  if (granted) return "granted";
  return canAskAgain ? "undecided" : "denied";
}

async function expoPushToken(): Promise<string> {
  const projectId: string = Constants.expoConfig?.extra?.eas?.projectId;
  const { data } = await Notifications.getExpoPushTokenAsync({ projectId });
  return data;
}

/** Remember what the server has; a change moves this phone in or out of the places GAIA can use. */
async function setRegistered(
  userId: string,
  isRegistered: boolean,
): Promise<void> {
  const before = await readPhoneState(userId);
  if (before.isRegistered === isRegistered) return;
  await updatePhoneState(userId, () => ({ isRegistered }));
  await queryClient.invalidateQueries({
    queryKey: settingsKeys.chatChannelPriority,
  });
}

async function register(userId: string): Promise<void> {
  const [token, { device_id, platform }] = await Promise.all([
    expoPushToken(),
    getDeviceInfo(),
  ]);
  await api.post("/notifications/register-device", {
    token,
    platform,
    device_id,
  });
  await setRegistered(userId, true);
}

async function unregister(userId: string): Promise<void> {
  const { device_id } = await getDeviceInfo();
  await api.post("/notifications/unregister-device", { device_id });
  await setRegistered(userId, false);
}

async function sync(): Promise<void> {
  const userId = currentSession()?.user.id;
  if (!userId) return;
  const permission = permissionOf(await Notifications.getPermissionsAsync());
  const { isOff, isRegistered } = await readPhoneState(userId);
  usePhoneNotificationsStore.setState({ permission, isOff });
  if (permission === "granted" && !isOff) {
    await describeNotifications();
    // On every open, even unchanged: it renews the token and keeps this phone in reach.
    await register(userId);
  } else if (isRegistered) await unregister(userId);
}

// One at a time, so a switch flipped back and forth, or a person changing, ends as it was left.
let last: Promise<unknown> = Promise.resolve();

function inTurn(work: () => Promise<void>): Promise<void> {
  const next = last.then(work);
  last = next.catch(() => undefined);
  return next;
}

/** Bring the server in line with what the system and the person allow on this phone. */
export const syncPhoneNotifications = (): Promise<void> => inTurn(sync);

/** Ask with the system's own prompt, which it shows once; then register if they agreed. */
export async function requestNotifications(): Promise<PushPermission> {
  await describeNotifications();
  const permission = permissionOf(
    await Notifications.requestPermissionsAsync({
      ios: { allowAlert: true, allowBadge: true, allowSound: true },
    }),
  );
  usePhoneNotificationsStore.setState({ permission });
  if (permission === "granted") await syncPhoneNotifications();
  return permission;
}

/** The switch in settings: it silences this phone alone. */
export async function setPhoneOff(isOff: boolean): Promise<void> {
  const userId = currentSession()?.user.id;
  if (!userId) return;
  const before = usePhoneNotificationsStore.getState().isOff;
  usePhoneNotificationsStore.setState({ isOff });
  await updatePhoneState(userId, () => ({ isOff }));
  try {
    await syncPhoneNotifications();
  } catch (error) {
    usePhoneNotificationsStore.setState({ isOff: before });
    await updatePhoneState(userId, () => ({ isOff: before }));
    throw error;
  }
}

/** Stop everything for the person who left, even offline: Apple and Google drop this phone's token. */
async function forgetPerson(): Promise<void> {
  await Notifications.unregisterForNotificationsAsync();
  await Notifications.dismissAllNotificationsAsync();
  await Notifications.setBadgeCountAsync(0);
}

useSessionStore.subscribe(({ session }, previous) => {
  // Opening the app restores a person; it does not replace one.
  if (!previous.session || isSamePerson(session, previous.session)) return;
  usePhoneNotificationsStore.setState({ permission: null, isOff: false });
  inTurn(forgetPerson).catch((error: unknown) =>
    console.warn("[notifications] could not clear the last person's:", error),
  );
});
