"use client";

import { useEffect } from "react";

import { useMessageScroller } from "@/components/ui/message-scroller";
import { useChatAsks } from "@/features/tasks/hooks/useChatAsks";
import { useChatStore } from "@/stores/chatStore";

const VIEWPORT = '[data-slot="message-scroller-viewport"]';

/**
 * A chat opens on its end: of a card taller than the screen that is the buttons, with the question
 * out of sight. Such a card is shown from its top, unless you already moved.
 */
export function useTallAskInView(): void {
  const { scrollToMessage } = useMessageScroller();
  const conversationId = useChatStore((state) => state.activeConversationId);
  const id = useChatAsks(conversationId)?.endsOn;

  useEffect(() => {
    if (!id) return;
    const row = document.querySelector<HTMLElement>(
      `[data-message-id="${CSS.escape(id)}"]`,
    );
    const viewport = row?.closest<HTMLElement>(VIEWPORT);
    if (!row || !viewport) return;
    const stop = new AbortController();
    // It grows as its text loads.
    const sizes = new ResizeObserver(() => {
      if (row.offsetHeight <= viewport.clientHeight) return;
      scrollToMessage(id, { align: "start" });
      stop.abort();
    });
    stop.signal.addEventListener("abort", () => sizes.disconnect());
    for (const move of ["pointerdown", "wheel", "keydown"])
      viewport.addEventListener(move, () => stop.abort(), {
        signal: stop.signal,
        passive: true,
      });
    sizes.observe(row);
    return () => stop.abort();
  }, [id, scrollToMessage]);
}
