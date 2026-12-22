import type { ConversationRecord } from "@gaia/shared/conversation/live";
import { useState } from "react";
import { Alert } from "react-native";
import { toast } from "sonner-native";
import { Field } from "@/components/card-kit/field";
import { FormSheet } from "@/components/card-kit/sheet";
import { showActions } from "@/components/card-kit/show-actions";
import { conversationActions } from "@/features/chat/conversation-sync";

const orSay = (change: Promise<void>, failure: string) =>
  change.catch(() => toast.error(failure));

function confirmDelete({ id, title }: ConversationRecord) {
  Alert.alert("Delete this chat?", `"${title}" will be gone for good.`, [
    { text: "Cancel", style: "cancel" },
    {
      text: "Delete",
      style: "destructive",
      onPress: () =>
        void orSay(conversationActions.remove(id), "Couldn't delete the chat"),
    },
  ]);
}

/** What holding a chat offers: rename, star, mark as unread, delete. */
export function useConversationMenu() {
  const [renaming, setRenaming] = useState<{
    id: string;
    title: string;
  } | null>(null);

  const open = (conversation: ConversationRecord) => {
    const { id, title, starred = false, isUnread = false } = conversation;
    showActions(
      [
        {
          id: "rename",
          label: "Rename",
          onPress: () => setRenaming({ id, title }),
        },
        {
          id: "star",
          label: starred ? "Remove star" : "Star",
          onPress: () =>
            void orSay(
              conversationActions.setStarred(id, !starred),
              "Couldn't change the star",
            ),
        },
        {
          id: "unread",
          label: isUnread ? "Mark as read" : "Mark as unread",
          onPress: () =>
            void orSay(
              conversationActions.setUnread(id, !isUnread),
              "Couldn't update the chat",
            ),
        },
        {
          id: "delete",
          label: "Delete",
          isDestructive: true,
          onPress: () => confirmDelete(conversation),
        },
      ],
      () => undefined,
    );
  };

  const close = () => setRenaming(null);
  const save = () => {
    const title = renaming?.title.trim();
    if (renaming && title)
      void orSay(
        conversationActions.rename(renaming.id, title),
        "Couldn't rename the chat",
      );
    close();
  };

  return {
    open,
    sheet: (
      <FormSheet
        title="Rename chat"
        isOpen={renaming !== null}
        onClose={close}
        onSave={save}
        saveLabel="Save"
      >
        <Field
          label="Name"
          value={renaming?.title ?? ""}
          onChange={(title) =>
            setRenaming((current) => current && { ...current, title })
          }
          onSubmit={save}
        />
      </FormSheet>
    ),
  };
}
