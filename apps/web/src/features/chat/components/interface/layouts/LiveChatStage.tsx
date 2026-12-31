"use client";

import {
  ChatStage,
  type ChatStageProps,
  type NewChat,
} from "@/features/chat/components/interface/layouts/ChatStage";
import { useNewChatOpening } from "@/features/chat/gaia/useNewChatOpening";
import { useTemporaryChatStore } from "@/features/chat/live/temporaryChat";

interface LiveChatStageProps extends Omit<ChatStageProps, "newChat"> {
  isNewChat: boolean;
  inputRef: NewChat["inputRef"];
  dragHandlers: NewChat["dragHandlers"];
}

/** The stage for the signed-in user's own chat. */
export function LiveChatStage({
  isNewChat,
  inputRef,
  dragHandlers,
  ...stage
}: Readonly<LiveChatStageProps>) {
  const opening = useNewChatOpening({ enabled: isNewChat });
  const temporary = useTemporaryChatStore((state) => state.next);
  return (
    <ChatStage
      {...stage}
      newChat={
        isNewChat ? { opening, temporary, inputRef, dragHandlers } : null
      }
    />
  );
}
