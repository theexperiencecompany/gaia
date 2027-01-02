import type React from "react";

import {
  MessageScroller,
  MessageScrollerButton,
  MessageScrollerContent,
  MessageScrollerViewport,
} from "@/components/ui/message-scroller";
import { ChatSection } from "@/features/chat/components/interface/sections/ChatSection";
import type { DragHandlers } from "./ChatLayout";

export interface ChatTranscriptProps {
  chatRef: React.RefObject<HTMLDivElement | null>;
  dragHandlers: DragHandlers;
}

/** The messages, in a scroller that follows the live edge and lets go when the reader scrolls up. Needs a MessageScrollerProvider above it. */
export function ChatTranscript({
  chatRef,
  dragHandlers,
}: Readonly<ChatTranscriptProps>) {
  return (
    <MessageScroller className="min-h-0 flex-1">
      <MessageScrollerViewport {...dragHandlers}>
        <MessageScrollerContent>
          <ChatSection chatRef={chatRef} />
        </MessageScrollerContent>
      </MessageScrollerViewport>
      <MessageScrollerButton />
    </MessageScroller>
  );
}
