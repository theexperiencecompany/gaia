import type React from "react";

import Composer from "@/features/chat/components/composer/Composer";
import { PaywallNotice } from "@/features/chat/components/composer/PaywallNotice";
import StarterText from "@/features/chat/components/interface/StarterText";
import { useNewChatOpening } from "@/features/chat/gaia/useNewChatOpening";
import { SetupChecklistBanner } from "@/features/setup-wizard/components/SetupChecklistBanner";

import { ChatSuggestions } from "./ChatSuggestions";

interface NewChatSectionProps {
  composerProps: {
    inputRef: React.RefObject<HTMLTextAreaElement | null>;
    scrollToBottom: () => void;
    fileUploadRef: React.RefObject<{
      attachFiles: (files: File[]) => Promise<void>;
    } | null>;
    hasMessages: boolean;
    voiceModeActive: () => void;
  };
  showUseCases: boolean;
}

export const NewChatSection: React.FC<NewChatSectionProps> = ({
  composerProps,
  showUseCases,
}) => {
  const opening = useNewChatOpening();
  return (
    <div className="relative flex w-full snap-start flex-col items-center px-4 scrollbar-default">
      <SetupChecklistBanner className="pt-4" />
      <div className="flex w-full max-w-7xl flex-col items-center justify-center pt-[12vh] sm:pt-[16vh]">
        <PaywallNotice className="mb-8" />
        {/* Held open until the reader's clock is known, so the message box never jumps. */}
        <div className="min-h-44">
          {opening && (
            <StarterText opening={opening} inputRef={composerProps.inputRef} />
          )}
        </div>
        <div className="mt-8 w-full max-w-7xl">
          <Composer {...composerProps} />
        </div>

        {!showUseCases && <ChatSuggestions first={opening?.suggestions} />}
        {/* <CardStackContainer /> */}
      </div>
    </div>
  );
};
