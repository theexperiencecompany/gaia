"use client";

import { conversationSections } from "@shared/conversation/live";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from "@/components/ui/accordion";
import { useInfiniteConversations } from "@/features/chat/hooks/useInfiniteConversations";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";
import { useSyncStatus } from "@/hooks/useBackgroundSync";
import { useChatStore } from "@/stores/chatStore";
import { ChatTab } from "./ChatTab";

export default function ChatsList() {
  const { initialSyncCompleted } = useSyncStatus();
  const { loadMoreConversations, isLoadingMore, hasMore, totalPages } =
    useInfiniteConversations();

  // Sentinel element ref for IntersectionObserver
  const sentinelRef = useRef<HTMLDivElement>(null);

  const conversations = useChatStore((state) => state.conversations);
  const sections = useMemo(
    () => conversationSections(conversations),
    [conversations],
  );

  // Show loading only when there are no cached conversations and hydration hasn't completed
  const isLoading = conversations.length === 0 && !initialSyncCompleted;

  // Every section starts expanded; only the ones the user closed stay closed.
  const [collapsedSections, setCollapsedSections] = useState<string[]>([]);
  const collapsed = new Set(collapsedSections);
  const openAccordions = sections.flatMap(({ label }) =>
    collapsed.has(label) ? [] : [label],
  );
  const setOpenAccordions = (open: string[]) => {
    const opened = new Set(open);
    setCollapsedSections(
      sections.flatMap(({ label }) => (opened.has(label) ? [] : [label])),
    );
  };

  // Direct scroll listener for infinite scroll - throttled with requestAnimationFrame
  useEffect(() => {
    // Skip if still loading (sentinel not rendered yet)
    if (isLoading) return;

    // Find the scrollable parent (SidebarContent with overflow-auto)
    const sentinel = sentinelRef.current;
    if (!sentinel) return;

    let scrollContainer: HTMLElement | null = sentinel.parentElement;
    while (scrollContainer) {
      const style = window.getComputedStyle(scrollContainer);
      if (style.overflowY === "auto" || style.overflowY === "scroll") {
        break;
      }
      scrollContainer = scrollContainer.parentElement;
    }

    if (!scrollContainer) return;

    let ticking = false;

    const handleScroll = () => {
      if (ticking) return;

      ticking = true;
      requestAnimationFrame(() => {
        const { scrollTop, scrollHeight, clientHeight } = scrollContainer!;
        const distanceFromBottom = scrollHeight - scrollTop - clientHeight;

        if (distanceFromBottom < 100 && hasMore && !isLoadingMore) {
          loadMoreConversations();
        }
        ticking = false;
      });
    };

    scrollContainer.addEventListener("scroll", handleScroll, { passive: true });

    // Check immediately in case we're already near bottom
    handleScroll();

    return () => {
      scrollContainer?.removeEventListener("scroll", handleScroll);
    };
  }, [isLoading, hasMore, isLoadingMore, loadMoreConversations]);

  return (
    <>
      {isLoading ? (
        <div className="flex items-center justify-center p-10">
          <MascotSpinner size="compact" />
        </div>
      ) : (
        <>
          <Accordion
            type="multiple"
            className="w-full p-0"
            value={openAccordions}
            onValueChange={setOpenAccordions}
          >
            {sections.map(({ label, conversations: chats }) => (
              <AccordionItem
                key={label}
                value={label}
                className="my-1 flex min-h-fit w-full flex-col items-start justify-start overflow-hidden py-1"
              >
                <AccordionTrigger className="w-full px-2 pt-0 pb-1 text-xs font-normal text-ink-ghost hover:text-ink-faint hover:no-underline">
                  {label}
                </AccordionTrigger>
                <AccordionContent className="w-full p-0!">
                  <div className="flex w-full flex-col gap-1">
                    {chats.map((conversation) => (
                      <ChatTab
                        key={conversation.id}
                        id={conversation.id}
                        name={conversation.description || conversation.title}
                        starred={conversation.starred ?? false}
                        isSystemGenerated={
                          conversation.isSystemGenerated ?? false
                        }
                        systemPurpose={conversation.systemPurpose ?? undefined}
                        isUnread={conversation.isUnread ?? false}
                        hasPendingApproval={conversation.awaitingApproval}
                      />
                    ))}
                  </div>
                </AccordionContent>
              </AccordionItem>
            ))}
          </Accordion>

          {/* Sentinel element for IntersectionObserver - detects when user scrolls near bottom */}
          <div ref={sentinelRef} className="h-1" aria-hidden="true" />

          {/* Loading indicator for infinite scroll */}
          {isLoadingMore && (
            <div className="flex items-center justify-center py-4">
              <MascotSpinner size="compact" />
            </div>
          )}

          {/* End of list indicator - only show when there were multiple pages */}
          {!hasMore && totalPages > 1 && conversations.length > 0 && (
            <div className="py-4 text-center text-xs text-ink-faint">
              You&apos;re all caught up
            </div>
          )}
        </>
      )}
    </>
  );
}
