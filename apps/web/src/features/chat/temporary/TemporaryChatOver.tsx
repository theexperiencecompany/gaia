"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { prepareNewChat } from "@/features/chat/utils/newChatNavigation";

/** In place of the message box once the temporary chat on screen has ended. */
export function TemporaryChatOver() {
  return (
    <div className="flex w-full justify-center">
      <div
        className={surfaceVariants({
          tone: "input",
          className: "searchbar flex items-center justify-between gap-3",
        })}
      >
        <p className="text-sm text-ink-muted">
          This temporary chat is over, and I've deleted it.
        </p>
        <GaiaButton size="sm" className="shrink-0" onPress={prepareNewChat}>
          New chat
        </GaiaButton>
      </div>
    </div>
  );
}
