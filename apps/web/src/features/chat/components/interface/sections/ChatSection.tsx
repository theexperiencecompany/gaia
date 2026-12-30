import type React from "react";

import ChatRenderer from "@/features/chat/components/interface/ChatRenderer";
import { useOlderHistory } from "@/features/chat/hooks/useOlderHistory";

interface ChatSectionProps {
  chatRef: React.RefObject<HTMLDivElement | null>;
}

/** Sibling loader so scroll-edge state changes never re-render ChatRenderer. */
function OlderHistoryLoader() {
  useOlderHistory();
  return null;
}

export const ChatSection: React.FC<ChatSectionProps> = ({ chatRef }) => {
  return (
    <div
      ref={chatRef}
      className="conversation_history mx-auto w-full max-w-(--breakpoint-lg) p-2 sm:p-4"
    >
      <OlderHistoryLoader />
      <ChatRenderer />
    </div>
  );
};
