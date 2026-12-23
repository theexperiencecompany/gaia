import { useCallback, useState } from "react";

import { delivery } from "@/features/chat/live/connection";

/** Retry from a bubble's action, one at a time. */
export const useRetryMessage = () => {
  const [isRetrying, setIsRetrying] = useState(false);

  const retryMessage = useCallback(
    async (conversationId: string, messageId: string) => {
      if (isRetrying) return;
      setIsRetrying(true);
      try {
        if (!(await delivery.retry(conversationId, messageId)))
          console.error(
            "[useRetryMessage] No user message to retry:",
            messageId,
          );
      } catch (error) {
        console.error("[useRetryMessage] Error retrying message:", error);
      } finally {
        setIsRetrying(false);
      }
    },
    [isRetrying],
  );

  return { retryMessage, isRetrying };
};
