import type React from "react";

import Composer from "@/features/chat/components/composer/Composer";
import IntentSuggestions from "@/features/chat/components/composer/IntentSuggestions";
import { PaywallNotice } from "@/features/chat/components/composer/PaywallNotice";
import StarterText from "@/features/chat/components/interface/StarterText";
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
  return (
    <div className="relative flex w-full snap-start flex-col items-center px-4 scrollbar-default">
      <SetupChecklistBanner className="pt-4" />
      <div className="flex w-full max-w-7xl flex-col items-center justify-center pt-[12vh] sm:pt-[25vh]">
        <PaywallNotice className="mb-8" />
        <div className="flex flex-col items-center gap-2">
          <StarterText />
        </div>
        <div className="mt-12 w-full max-w-7xl">
          <Composer {...composerProps} />
        </div>

        {!showUseCases && <ChatSuggestions />}
        {!showUseCases && <IntentSuggestions placement="below" />}
        {/* <CardStackContainer /> */}
      </div>
    </div>
  );
};
