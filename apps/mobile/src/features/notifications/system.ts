import type { PushData } from "@gaia/shared/api/generated";
import * as Notifications from "expo-notifications";
import { Platform } from "react-native";
import { Uniwind } from "uniwind";
import { useConversationListStore } from "@/features/chat/chat-stores";
import { currentSession } from "@/lib/session";

/** What a push says the app should do with it; null for a notification GAIA's server did not send. */
export function pushDataOf(
  notification: Notifications.Notification,
): PushData | null {
  const data = notification.request.content.data as PushData | null | undefined;
  return data?.notification_id && data.user_id ? data : null;
}

/** News already on screen needs no banner, and another account's is not for this person. */
function isWorthShowing(push: PushData): boolean {
  const { activeConversationId } = useConversationListStore.getState();
  return (
    push.user_id === currentSession()?.user.id &&
    (push.conversation_id == null ||
      push.conversation_id !== activeConversationId)
  );
}

// With the app open a banner is enough: only what must interrupt makes a sound.
Notifications.setNotificationHandler({
  handleNotification: async (notification) => {
    const push = pushDataOf(notification);
    const isShown = push !== null && isWorthShowing(push);
    const { content } = notification.request;
    const interrupts =
      "interruptionLevel" in content &&
      content.interruptionLevel === "timeSensitive";
    return {
      shouldShowBanner: isShown,
      shouldShowList: isShown,
      shouldPlaySound: isShown && interrupts,
      shouldSetBadge: true,
    };
  },
});

const { AndroidImportance, AndroidNotificationVisibility } = Notifications;

/** Ids as the server names them (push_policy.PushChannel); what a channel does can never change. */
const CHANNELS = {
  "urgent-1": {
    name: "Reminders and urgent",
    importance: AndroidImportance.HIGH,
  },
  "asks-1": { name: "Needs your OK", importance: AndroidImportance.HIGH },
  "messages-1": { name: "Messages", importance: AndroidImportance.HIGH },
  "quiet-1": { name: "Quiet updates", importance: AndroidImportance.LOW },
} as const;

/** What iOS shows in place of the text while previews are hidden, by the server's PushCategory. */
const CATEGORIES = {
  approval: "Needs your OK",
  reminder: "Reminder",
  reply: "New message",
  plain: "Update",
} as const;

/** Tell the system about GAIA's kinds of notification, before the first one can arrive. */
export async function describeNotifications(): Promise<void> {
  if (Platform.OS === "android") {
    await Promise.all(
      Object.entries(CHANNELS).map(([id, channel]) =>
        Notifications.setNotificationChannelAsync(id, {
          ...channel,
          lockscreenVisibility: AndroidNotificationVisibility.PRIVATE,
          lightColor: String(Uniwind.getCSSVariable("--color-accent")),
        }),
      ),
    );
    return;
  }
  // One at a time: each call reads the system's list and writes it back whole.
  for (const [id, previewPlaceholder] of Object.entries(CATEGORIES))
    await Notifications.setNotificationCategoryAsync(id, [], {
      previewPlaceholder,
    });
}
