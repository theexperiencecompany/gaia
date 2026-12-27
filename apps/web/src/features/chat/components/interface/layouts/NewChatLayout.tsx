"use client";

import type React from "react";
import Composer from "@/features/chat/components/composer/Composer";
import { PaywallNotice } from "@/features/chat/components/composer/PaywallNotice";
import { NewChatPage } from "@/features/chat/components/interface/NewChatPage";
import { useNewChatOpening } from "@/features/chat/gaia/useNewChatOpening";
import { useTemporaryChatStore } from "@/features/chat/live/temporaryChat";
import { TemporaryChatPage } from "@/features/chat/temporary/TemporaryChatPage";
import { SetupChecklistBanner } from "@/features/setup-wizard/components/SetupChecklistBanner";

interface NewChatLayoutProps {
  dragHandlers: {
    onDragEnter: (e: React.DragEvent<HTMLElement>) => void;
    onDragOver: (e: React.DragEvent<HTMLElement>) => void;
    onDragLeave: (e: React.DragEvent<HTMLElement>) => void;
    onDrop: (e: React.DragEvent<HTMLElement>) => void;
  };
  composerProps: React.ComponentProps<typeof Composer>;
}

/** The user's own new chat: what is going on for them, and the real message box. */
export function NewChatLayout({
  dragHandlers,
  composerProps,
}: Readonly<NewChatLayoutProps>) {
  const opening = useNewChatOpening();
  const temporary = useTemporaryChatStore((state) => state.next);
  const composer = (
    <>
      <PaywallNotice className="mb-10" />
      <Composer {...composerProps} />
    </>
  );
  return (
    <div className="flex h-full flex-col overflow-y-auto" {...dragHandlers}>
      <SetupChecklistBanner className="px-4 pt-4" />
      <div className="flex-1">
        {/* The server does not know the reader's clock, so this waits for the page's own. */}
        {opening && temporary && (
          <TemporaryChatPage
            kind={temporary}
            opening={opening}
            inputRef={composerProps.inputRef}
            composer={composer}
          />
        )}
        {opening && !temporary && (
          <NewChatPage
            opening={opening}
            inputRef={composerProps.inputRef}
            composer={composer}
          />
        )}
      </div>
    </div>
  );
}
