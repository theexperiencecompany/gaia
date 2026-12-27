"use client";

import { SCREEN_ITEM_KIND } from "@shared/conversation";
import { useMemo, useState } from "react";

import { useLiveConversation } from "@/features/chat/live/liveConversationStore";
import { stopConversation } from "@/features/chat/live/stopConversation";
import {
  useLiveLoading,
  useOpenConversation,
} from "@/features/chat/live/useLiveChat";
import { runsOf } from "@/features/tasks/model/chatRuns";

/** The run going on in a task's chat, followed live as that chat itself does. */
export function useLiveRun(chatId: string | undefined) {
  const conversationId = chatId ?? null;
  useOpenConversation(conversationId);
  const { isLoading, loadingText } = useLiveLoading(conversationId);
  const { items } = useLiveConversation(conversationId).view;
  const work = useMemo(
    () =>
      runsOf(items)
        .at(-1)
        ?.items.findLast((item) => item.kind === SCREEN_ITEM_KIND.WORK),
    [items],
  );
  // The chat is quiet a moment before the run is over, so its last line stands until then.
  const [said, setSaid] = useState<string>();
  if (isLoading && loadingText !== said) setSaid(loadingText);
  const [isStopping, setIsStopping] = useState(false);
  return {
    /** Unset until the chat says something of it: it may have none, or still be on its way. */
    now: isStopping ? "Stopping" : said,
    work,
    isStopping,
    stop: async () => {
      if (!chatId) return;
      setIsStopping(true);
      if (!(await stopConversation(chatId))) setIsStopping(false);
    },
  };
}
