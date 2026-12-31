import type React from "react";

import {
  MessageScroller,
  MessageScrollerButton,
  MessageScrollerContent,
  MessageScrollerViewport,
} from "@/components/ui/message-scroller";
import { ChatSection } from "@/features/chat/components/interface/sections/ChatSection";

interface ChatTranscriptProps {
  chatRef: React.RefObject<HTMLDivElement | null>;
  dragHandlers: React.DOMAttributes<HTMLDivElement>;
}

/**
 * The scrollable transcript: the message scroller follows the live edge while
 * streaming and releases when the reader scrolls up. Must render inside
 * MessageScrollerProvider.
 */
export const ChatTranscript: React.FC<ChatTranscriptProps> = ({
  chatRef,
  dragHandlers,
}) => {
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
};
