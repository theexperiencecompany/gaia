import * as Notifications from "expo-notifications";
import { create } from "zustand";
import { currentSession } from "@/lib/session";
import {
  permissionOf,
  requestNotifications,
  usePhoneNotificationsStore,
} from "./phone-notifications";
import { readPhoneState, updatePhoneState } from "./phone-state";

const MOST_OFFERS = 2;
const OFFER_AGAIN_AFTER_MS = 7 * 24 * 60 * 60 * 1000;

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

/**
 * Onboarding's last step: straight to the system's prompt, as its own screen is the explanation.
 * It is the one offer: a chat never asks again.
 */
export async function offerNotifications(): Promise<
  "granted" | "denied" | "unavailable"
> {
  if (!(await canOfferNotifications())) {
    const { permission } = usePhoneNotificationsStore.getState();
    return permission === "granted" ? "granted" : "unavailable";
  }
  const userId = currentSession()?.user.id;
  if (userId) await updatePhoneState(userId, { offers: MOST_OFFERS });
  return (await requestNotifications()) === "granted" ? "granted" : "denied";
}

/** Offer notifications in a chat where GAIA just started work: twice at most, a week apart. */
export async function offerWhileWorking(): Promise<void> {
  const userId = currentSession()?.user.id;
  if (!userId || !(await canOfferNotifications())) return;
  const { offers, offeredAt } = await readPhoneState(userId);
  const isTooSoon =
    offeredAt !== null &&
    Date.now() - Date.parse(offeredAt) < OFFER_AGAIN_AFTER_MS;
  if (offers >= MOST_OFFERS || isTooSoon) return;
  await updatePhoneState(userId, {
    offers: offers + 1,
    offeredAt: new Date().toISOString(),
  });
  useOfferStore.setState({ isOpen: true });
}
