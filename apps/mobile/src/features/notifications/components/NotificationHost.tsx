import * as Notifications from "expo-notifications";
import { useEffect } from "react";
import { AppState, Platform } from "react-native";
import { useConversationListStore } from "@/features/chat/chat-stores";
import { holdWhile, useHold } from "@/lib/holds";
import { useSessionStore } from "@/lib/session";
import {
  syncPhoneNotifications,
  usePhoneNotificationsStore,
} from "../phone-notifications";
import { actOnPush } from "../push-actions";
import { pushDataOf } from "../system";
import { OfferSheet } from "./OfferSheet";

const report = (what: string) => (error: unknown) =>
  console.warn(`[notifications] ${what}:`, error);

/** When it arrived, in milliseconds: iOS counts in seconds, Android in milliseconds. */
const arrivedAt = ({ date }: Notifications.Notification) =>
  Platform.OS === "ios" ? date * 1000 : date;

/** Take away the notifications of chats read since they arrived, here or on another device. */
async function dismissRead(): Promise<void> {
  const readAt = new Map(
    useConversationListStore
      .getState()
      .conversations.flatMap(({ id, isUnread, updatedAt }) =>
        isUnread ? [] : [[id, updatedAt.getTime()] as const],
      ),
  );
  const shown = await Notifications.getPresentedNotificationsAsync();
  await Promise.all(
    shown.map((notification) => {
      const read = readAt.get(pushDataOf(notification)?.conversation_id ?? "");
      return read !== undefined && read >= arrivedAt(notification)
        ? Notifications.dismissNotificationAsync(
            notification.request.identifier,
          )
        : undefined;
    }),
  );
}

/** Keeps this phone's notifications in step with the account while the app is open, and does what was pressed on one. */
export function NotificationHost() {
  // Nobody while the account waits to be erased: restoring it signs the phone up again at once.
  const userId = useSessionStore(({ session }) =>
    session?.user.eraseAfter ? undefined : session?.user.id,
  );
  const isAllowed = usePhoneNotificationsStore(
    ({ permission }) => permission === "granted",
  );
  const unread = useConversationListStore(
    ({ conversations }) =>
      conversations.filter(({ isUnread }) => isUnread).length,
  );
  const response = Notifications.useLastNotificationResponse();

  useEffect(() => {
    if (!userId) return;
    const sync = () =>
      void syncPhoneNotifications().catch(report("could not sync this phone"));
    sync();
    const subscription = AppState.addEventListener("change", (state) => {
      if (state === "active") sync();
    });
    return () => subscription.remove();
  }, [userId]);

  useEffect(() => {
    if (!isAllowed) return;
    Notifications.setBadgeCountAsync(unread)
      .then(dismissRead)
      .catch(report("could not clear what was read"));
  }, [isAllowed, unread]);

  const push = response ? pushDataOf(response.notification) : null;
  // A reload would forget the tap, also while the session is still being restored.
  useHold(push !== null);

  // Tapped while signed out or locked, it waits here until someone is let in.
  useEffect(() => {
    if (!response || !push || !userId) return;
    // Cleared first, so a reload never does it twice.
    Notifications.clearLastNotificationResponse();
    const { actionIdentifier: action, userText: text } = response;
    holdWhile(actOnPush(push, { action, text }, userId)).catch(
      report("could not be finished"),
    );
  }, [response, push, userId]);

  return userId ? <OfferSheet /> : null;
}
