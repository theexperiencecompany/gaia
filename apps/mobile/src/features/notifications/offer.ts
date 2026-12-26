import { createNotificationOffer } from "@gaia/shared/notifications/offer";
import * as Notifications from "expo-notifications";
import { create } from "zustand";
import { preferencesApi } from "@/features/settings/settings-api";
import { holdWhile } from "@/lib/holds";
import { currentSession } from "@/lib/session";
import {
  permissionOf,
  requestNotifications,
  usePhoneNotificationsStore,
} from "./phone-notifications";
import { readPhoneState, updatePhoneState } from "./phone-state";

interface OfferState {
  /** Whether GAIA's offer is on screen. */
  isOpen: boolean;
  /** What a yes changes for this person, when it does. */
  movesHere: string | null;
}

export const useOfferStore = create<OfferState>(() => ({
  isOpen: false,
  movesHere: null,
}));

const offer = createNotificationOffer({
  currentUserId: () => currentSession()?.user.id,
  readPermission: async () => {
    const permission = permissionOf(await Notifications.getPermissionsAsync());
    usePhoneNotificationsStore.setState({ permission });
    return permission;
  },
  readState: readPhoneState,
  updateState: updatePhoneState,
  askSystem: requestNotifications,
  readOrder: preferencesApi.fetchChatChannelPriority,
  showOffer: (movesHere) => useOfferStore.setState({ isOpen: true, movesHere }),
});

/** The one place this phone asks for notifications, for onboarding's step and for the app's opening. */
export const notificationOffer = {
  ...offer,
  // A yes is recorded before the system asks: a reload in between would lose the prompt for good.
  accept: () => holdWhile(offer.accept()),
};
