"use client";

import { Chip } from "@heroui/react";
import { Clock04Icon } from "@icons";
import { SidebarHeaderButton } from "@/components/layout/headers/SidebarHeaderButton";
import { GaiaButton } from "@/components/shared/GaiaButton";
import {
  temporaryChats,
  useTemporaryChatStore,
} from "@/features/chat/live/temporaryChat";
import { useActiveChatRouteId } from "@/features/chat/utils/chatNavigation";
import { useChatStore } from "@/stores/chatStore";

/** In the top bar: makes a new chat temporary, then says that it is and ends it. */
export function TemporaryChatControls() {
  const id = useActiveChatRouteId();
  const isNewChat = useChatStore(
    (state) => state.activeConversationId === null,
  );
  const isChosen = useTemporaryChatStore((state) => state.next !== null);
  const isOpen = useTemporaryChatStore((state) => state.chat !== null);

  if (isOpen)
    return (
      <div className="mr-1 flex items-center gap-2">
        <Chip size="sm" variant="soft">
          <Clock04Icon className="size-3.5" />
          <Chip.Label>Temporary</Chip.Label>
        </Chip>
        <GaiaButton
          size="sm"
          variant="default-soft"
          onPress={temporaryChats.end}
        >
          End chat
        </GaiaButton>
      </div>
    );
  if (id || !isNewChat) return null;
  const label = isChosen ? "Make it an ordinary chat" : "Temporary chat";
  return (
    <SidebarHeaderButton
      aria-label={label}
      tooltip={label}
      onPress={isChosen ? temporaryChats.unchoose : temporaryChats.choose}
    >
      <Clock04Icon
        className={`max-h-5 min-h-5 max-w-5 min-w-5 ${isChosen ? "text-accent" : ""}`}
      />
    </SidebarHeaderButton>
  );
}
