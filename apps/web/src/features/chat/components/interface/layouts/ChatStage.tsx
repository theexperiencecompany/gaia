"use client";

import type { TemporaryChat } from "@shared/api/generated";
import type { Opening } from "@shared/mascot/moments";
import type React from "react";

import {
  NewChatHeader,
  NewChatSuggestionsTray,
} from "@/features/chat/components/interface/NewChatPage";
import { useNewChatOpening } from "@/features/chat/gaia/useNewChatOpening";
import { useTemporaryChatStore } from "@/features/chat/live/temporaryChat";
import { MemorySwitch } from "@/features/chat/temporary/MemorySwitch";
import { TemporaryChatHeader } from "@/features/chat/temporary/TemporaryChatHeader";
import { SetupChecklistBanner } from "@/features/setup-wizard/components/SetupChecklistBanner";

export interface NewChat {
  /** Null until the page knows the reader's clock, which the server does not. */
  opening: Opening | null;
  temporary: TemporaryChat | null;
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
  dragHandlers: React.DOMAttributes<HTMLDivElement>;
}

interface ChatStageProps {
  /** Set while the chat has nothing in it yet; null shows the transcript. */
  newChat: NewChat | null;
  transcript: React.ReactNode;
  /** The message box, or what stands in its place. */
  bottomBar: React.ReactNode;
}

/**
 * A new chat and an open one share this one tree, so the message box is never
 * remounted by the first send: a remount drops what is typed into it just then.
 */
export function ChatStage({
  newChat,
  transcript,
  bottomBar,
}: Readonly<ChatStageProps>) {
  const opening = newChat?.opening;
  return (
    <div
      className={
        newChat
          ? "flex h-full flex-col overflow-y-auto"
          : "flex h-full min-h-0 flex-col"
      }
      {...newChat?.dragHandlers}
    >
      {newChat && <SetupChecklistBanner className="px-4 pt-4" />}
      <div className={newChat ? "flex-1" : "contents"}>
        <div
          className={
            newChat
              ? "flex min-h-full flex-col items-center justify-center px-4 py-8"
              : "contents"
          }
        >
          {!newChat && transcript}
          {opening &&
            (newChat.temporary ? (
              <TemporaryChatHeader
                opening={opening}
                inputRef={newChat.inputRef}
              />
            ) : (
              <NewChatHeader opening={opening} inputRef={newChat.inputRef} />
            ))}
          {/* Clear of the tab that stands up behind a new chat's message box. */}
          <div className={newChat ? "w-full pt-16" : "shrink-0 pb-2"}>
            {(!newChat || opening) && bottomBar}
          </div>
          {opening &&
            (newChat.temporary ? (
              <div className="w-full max-w-md pt-4">
                <MemorySwitch isOn={newChat.temporary === "with_memory"} />
              </div>
            ) : (
              // Its room stays while it is gone, so the message box never moves.
              <NewChatSuggestionsTray suggestions={opening.suggestions} />
            ))}
        </div>
      </div>
    </div>
  );
}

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
