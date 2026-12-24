import {
  acceptNotifications,
  canOfferNotifications,
  declineNotifications,
} from "@/features/notifications/offer";
import { usePhoneNotificationsStore } from "@/features/notifications/phone-notifications";
import type { ReachPort } from "./onboarding-ports";

/**
 * Settles with their answer to the system. Telling the server about this phone goes on behind
 * the first chat: it needs the network, and the app does it again each time it opens.
 */
const accept = () =>
  new Promise<void>((resolve, reject) => {
    const stop = usePhoneNotificationsStore.subscribe(({ permission }) => {
      if (permission === "undecided" || permission === null) return;
      stop();
      resolve();
    });
    acceptNotifications()
      .then(() => resolve(), reject)
      .finally(stop);
  });

export const reachPort: ReachPort = {
  canAsk: canOfferNotifications,
  accept,
  decline: declineNotifications,
};
