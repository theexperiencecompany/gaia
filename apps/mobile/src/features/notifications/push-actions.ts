import type { ReminderResponse } from "@gaia/shared/api/generated";
import { createPushActions } from "@gaia/shared/notifications/pushActions";
import { toast } from "sonner-native";
import { approvalsApi } from "@/features/chat/approvals-api";
import { chatPersistence, liveStore } from "@/features/chat/chat-stores";
import {
  conversationActions,
  conversationSync,
} from "@/features/chat/conversation-sync";
import { useDraftStore } from "@/features/chat/draft-store";
import { sendMessage } from "@/features/chat/live-store";
import { api } from "@/lib/api";
import { openPush } from "./open-push";

/** Do what someone pressed on a notification of theirs, in the app it just opened. */
export const actOnPush = createPushActions({
  open: openPush,
  readApproval: async (conversationId, approvalId) => {
    await conversationSync.refetch(conversationId);
    const { items } = liveStore.liveConversation(conversationId).view;
    const cards = items.flatMap((item) =>
      item.kind === "work" ? item.approvals : [],
    );
    return (
      cards.find(({ data }) => data.approval_id === approvalId)?.data ?? null
    );
  },
  decide: approvalsApi.postApprovalDecision,
  send: async (conversationId, text) => {
    // A send into a chat not restored yet would stand alone, with its saved messages gone.
    await chatPersistence.restore(conversationId);
    sendMessage(conversationId, {
      text,
      replyTo: null,
      attachments: [],
      tool: null,
    });
  },
  keepDraft: (text) => {
    void conversationActions.open(null);
    useDraftStore.getState().append(text);
  },
  snooze: (reminderId, notificationId) =>
    api.post<ReminderResponse>(
      `/reminders/${encodeURIComponent(reminderId)}/snooze`,
      { notification_id: notificationId },
    ),
  say: (message) => void toast(message),
  sayFailed: (message) => void toast.error(message),
  onError: (what, error) => console.warn(`[notifications] ${what}:`, error),
});
