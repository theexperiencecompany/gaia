"use client";

import type React from "react";
import Composer from "@/features/chat/components/composer/Composer";
import { PaywallNotice } from "@/features/chat/components/composer/PaywallNotice";
import { NewChatPage } from "@/features/chat/components/interface/NewChatPage";
import { useNewChatOpening } from "@/features/chat/gaia/useNewChatOpening";
import { useFirstSteps } from "@/features/first-steps/hooks/useFirstSteps";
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

/** The user's own new chat: what is going on for them, their first steps, and the real message box. */
export function NewChatLayout({
  dragHandlers,
  composerProps,
}: Readonly<NewChatLayoutProps>) {
  const opening = useNewChatOpening();
  const { steps, isVisible } = useFirstSteps();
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
        {opening ? (
          <NewChatPage
            opening={opening}
            inputRef={composerProps.inputRef}
            steps={isVisible ? steps : null}
            composer={composer}
          />
        ) : (
          // The server does not know the reader's clock; the message box is where it will be.
          <div className="flex min-h-full flex-col justify-end px-4 pb-2">
            {composer}
          </div>
        )}
      </div>
    </div>
  );
}
