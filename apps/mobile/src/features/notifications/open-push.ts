import type { PushData } from "@gaia/shared/api/generated";
import { router } from "expo-router";
import * as WebBrowser from "expo-web-browser";
import { toast } from "sonner-native";
import { useConversationListStore } from "@/features/chat/chat-stores";
import {
  conversationActions,
  conversationSync,
} from "@/features/chat/conversation-sync";

const isKnown = (conversationId: string) =>
  useConversationListStore
    .getState()
    .conversations.some(({ id }) => id === conversationId);

/** Show a chat this phone may not have yet, or that may be gone by now. */
async function openChat(conversationId: string): Promise<void> {
  try {
    await conversationSync.syncPushed([conversationId]);
  } catch (error) {
    if (!isKnown(conversationId)) {
      toast.error("Couldn't open that chat", {
        description: "Check your connection and try again.",
      });
      return;
    }
    // Offline, the copy on this phone still opens.
    console.warn("[notifications] opening a chat without a sync:", error);
  }
  if (!isKnown(conversationId)) {
    toast("That chat is gone.");
    return;
  }
  await conversationActions.open(conversationId);
}

/** Go where a tapped notification points, for the person it was sent to. */
export async function openPush(push: PushData, userId: string): Promise<void> {
  if (push.user_id !== userId) {
    toast("That was for another account.");
    return;
  }
  switch (push.opens) {
    case "connected_apps":
      router.push("/settings/connected-apps");
      return;
    case "usage":
      router.push("/settings/usage");
      return;
    case "memories":
      router.push("/settings/memories");
      return;
    case "browser":
      if (push.link) {
        await WebBrowser.openBrowserAsync(push.link);
        return;
      }
      break;
    case "chat":
      break;
    default: {
      // A newer server's screen: its chat is still the place to look.
      const unknown: never = push.opens;
      console.warn("[notifications] unknown screen:", unknown);
    }
  }
  router.dismissTo("/");
  if (push.conversation_id) await openChat(push.conversation_id);
}
