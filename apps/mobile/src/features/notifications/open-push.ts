import type { PushData } from "@gaia/shared/api/generated";
import { router } from "expo-router";
import * as WebBrowser from "expo-web-browser";
import { toast } from "sonner-native";
import {
  useConversationListStore,
  useTemporaryChatStore,
} from "@/features/chat/chat-stores";
import {
  conversationActions,
  conversationSync,
} from "@/features/chat/conversation-sync";

const isKnown = (conversationId: string) =>
  useConversationListStore
    .getState()
    .conversations.some(({ id }) => id === conversationId);

/** Show a chat this phone may not have yet; false, and a toast, for one that is gone or cannot be read. */
async function openChat(conversationId: string): Promise<boolean> {
  // Never on the list: it is on the screen, or it is gone.
  if (useTemporaryChatStore.getState().chat?.id === conversationId) return true;
  try {
    await conversationSync.syncPushed([conversationId]);
  } catch (error) {
    if (!isKnown(conversationId)) {
      toast.error("Couldn't open that chat", {
        description: "Check your connection and try again.",
      });
      return false;
    }
    // Offline, the copy on this phone still opens.
    console.warn("[notifications] opening a chat without a sync:", error);
  }
  if (!isKnown(conversationId)) {
    toast("That chat is gone.");
    return false;
  }
  try {
    await conversationActions.open(conversationId);
  } catch (error) {
    // It is on screen all the same, and marked read once the server can be reached.
    console.warn("[notifications] could not mark a chat as read:", error);
  }
  return true;
}

/** Go where a notification points; whether its chat is now on screen. */
export async function openPush(push: PushData): Promise<boolean> {
  switch (push.opens) {
    case "connected_apps":
      router.push("/integrations");
      return false;
    case "usage":
      router.push("/settings/usage");
      return false;
    case "memories":
      router.push("/settings/memories");
      return false;
    case "browser":
      if (push.link) {
        await WebBrowser.openBrowserAsync(push.link);
        return false;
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
  return push.conversation_id ? openChat(push.conversation_id) : false;
}
