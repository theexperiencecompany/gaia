"use client";

import type { TemporaryChat } from "@shared/api/generated";
import type { Opening } from "@shared/mascot/moments";
import type { DragEvent, ReactNode, RefObject } from "react";
import {
  NewChatGreeting,
  NewChatSuggestions,
} from "@/features/chat/components/interface/NewChat";
import { MemorySwitch } from "@/features/chat/temporary/MemorySwitch";
import { TemporaryChatGreeting } from "@/features/chat/temporary/TemporaryChatGreeting";
import { SetupChecklistBanner } from "@/features/setup-wizard/components/SetupChecklistBanner";
import { cn } from "@/lib/utils";

export interface DragHandlers {
  onDragEnter: (e: DragEvent<HTMLElement>) => void;
  onDragOver: (e: DragEvent<HTMLElement>) => void;
  onDragLeave: (e: DragEvent<HTMLElement>) => void;
  onDrop: (e: DragEvent<HTMLElement>) => void;
}

interface ChatLayoutProps {
  /** The messages; null in a new chat, which has none to show. */
  transcript: ReactNode | null;
  /** How a new chat opens; null until the page knows the reader's clock, which the server does not. */
  opening: Opening | null;
  temporary: TemporaryChat | null;
  /** The message box, which GAIA looks at while someone writes. */
  inputRef: RefObject<HTMLTextAreaElement | null>;
  dragHandlers: DragHandlers;
  messageBox: ReactNode;
}

/**
 * The chat screen, with or without messages.
 *
 * The message box is the same child of the same element in both, so the first message
 * never rebuilds it under someone already typing the next one.
 */
export function ChatLayout({
  transcript,
  opening,
  temporary,
  inputRef,
  dragHandlers,
  messageBox,
}: Readonly<ChatLayoutProps>) {
  const isNew = transcript === null;
  return (
    <div
      className={cn(
        "flex h-full min-h-0 flex-col",
        isNew && "overflow-y-auto [&>*]:shrink-0",
      )}
      {...(isNew ? dragHandlers : undefined)}
    >
      {isNew ? (
        <>
          <SetupChecklistBanner className="px-4 pt-4" />
          {opening && (
            <div className="mt-auto flex flex-col items-center px-4 pt-8">
              {temporary ? (
                <TemporaryChatGreeting opening={opening} inputRef={inputRef} />
              ) : (
                <NewChatGreeting opening={opening} inputRef={inputRef} />
              )}
            </div>
          )}
        </>
      ) : (
        transcript
      )}
      {(!isNew || opening) && (
        // In a new chat, clear of the tab that stands up behind the message box.
        <div className={isNew ? "px-4 pt-16" : "shrink-0 pb-2"}>
          {messageBox}
        </div>
      )}
      {isNew && opening && (
        <div className="mb-auto flex flex-col items-center px-4 pt-4 pb-8">
          {temporary ? (
            <div className="w-full max-w-md">
              <MemorySwitch isOn={temporary === "with_memory"} />
            </div>
          ) : (
            <NewChatSuggestions suggestions={opening.suggestions} />
          )}
        </div>
      )}
    </div>
  );
}
