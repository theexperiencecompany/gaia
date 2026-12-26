import type React from "react";

import ChatRenderer from "@/features/chat/components/interface/ChatRenderer";
import { useOlderHistory } from "@/features/chat/hooks/useOlderHistory";
import { useTallAskInView } from "@/features/chat/hooks/useTallAskInView";

interface ChatSectionProps {
  chatRef: React.RefObject<HTMLDivElement | null>;
}

export const ChatSection: React.FC<ChatSectionProps> = ({ chatRef }) => {
  useOlderHistory();
  useTallAskInView();
  return (
    <div
      ref={chatRef}
      className="conversation_history mx-auto w-full max-w-(--breakpoint-lg) p-2 sm:p-4"
    >
      <ChatRenderer />
    </div>
  );
};
