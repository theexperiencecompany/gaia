import { createNotificationOffer } from "@gaia/shared/notifications/offer";
import * as Notifications from "expo-notifications";
import { create } from "zustand";
import { currentSession } from "@/lib/session";
import {
  permissionOf,
  requestNotifications,
  usePhoneNotificationsStore,
} from "./phone-notifications";
import { readPhoneState, updatePhoneState } from "./phone-state";

/** Whether GAIA's offer is on screen. */
export const useOfferStore = create<{ isOpen: boolean }>(() => ({
  isOpen: false,
}));

/** The one place this phone asks for notifications, for onboarding's step and for the app's opening. */
export const notificationOffer = createNotificationOffer({
  currentUserId: () => currentSession()?.user.id,
  readPermission: async () => {
    const permission = permissionOf(await Notifications.getPermissionsAsync());
    usePhoneNotificationsStore.setState({ permission });
    return permission;
  },
  readState: readPhoneState,
  updateState: updatePhoneState,
  askSystem: requestNotifications,
  showOffer: () => useOfferStore.setState({ isOpen: true }),
});
