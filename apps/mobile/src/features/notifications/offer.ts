import {
  mayOffer,
  type NotificationOffers,
  offerAccepted,
  offeredOnce,
} from "@gaia/shared/settings";
import * as Notifications from "expo-notifications";
import { create } from "zustand";
import { currentSession } from "@/lib/session";
import {
  permissionOf,
  requestNotifications,
  usePhoneNotificationsStore,
} from "./phone-notifications";
import { readPhoneState, updatePhoneState } from "./phone-state";

/** Whether GAIA's offer is on screen, in a chat. */
export const useOfferStore = create<{ isOpen: boolean }>(() => ({
  isOpen: false,
}));

/** Whether the system would still show its own prompt; it shows it once. */
export async function canOfferNotifications(): Promise<boolean> {
  const permission = permissionOf(await Notifications.getPermissionsAsync());
  usePhoneNotificationsStore.setState({ permission });
  return permission === "undecided";
}

type OfferChange = (state: NotificationOffers, now: Date) => NotificationOffers;

/** The one record of what was asked, which onboarding and the chat both read and write. */
async function record(change: OfferChange): Promise<void> {
  const userId = currentSession()?.user.id;
  if (userId)
    await updatePhoneState(userId, (state) => change(state, new Date()));
}

/** They said yes, in onboarding or in a chat: show the system's prompt, and never offer again. */
export async function acceptNotifications(): Promise<
  "granted" | "denied" | "unavailable"
> {
  await record((_state, now) => offerAccepted(now));
  if (!(await canOfferNotifications())) {
    const { permission } = usePhoneNotificationsStore.getState();
    return permission === "granted" ? "granted" : "unavailable";
  }
  return (await requestNotifications()) === "granted" ? "granted" : "denied";
}

/** They said "Not now" in onboarding: a chat may offer once more, a week from now at the earliest. */
export const declineNotifications = (): Promise<void> => record(offeredOnce);

/** Offer notifications in a chat where GAIA just started work, to someone who has not settled it. */
export async function offerWhileWorking(): Promise<void> {
  const userId = currentSession()?.user.id;
  if (!userId || !(await canOfferNotifications())) return;
  if (!mayOffer(await readPhoneState(userId), new Date())) return;
  // Counted as it is shown: closing it, or the app, is a "Not now" too.
  await record(offeredOnce);
  useOfferStore.setState({ isOpen: true });
}
