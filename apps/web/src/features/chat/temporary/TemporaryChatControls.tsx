"use client";

import { Chip } from "@heroui/react";
import { HourglassIcon } from "@icons";
import { useParams } from "next/navigation";
import { SidebarHeaderButton } from "@/components/layout/headers/SidebarHeaderButton";
import { GaiaButton } from "@/components/shared/GaiaButton";
import {
  temporaryChats,
  useTemporaryChatStore,
} from "@/features/chat/live/temporaryChat";
import { useChatStore } from "@/stores/chatStore";

/** In the top bar: makes a new chat temporary, then says that it is and ends it. */
export function TemporaryChatControls() {
  const { id } = useParams<{ id?: string }>();
  const isNewChat = useChatStore(
    (state) => state.activeConversationId === null,
  );
  const isChosen = useTemporaryChatStore((state) => state.next !== null);
  const isOpen = useTemporaryChatStore((state) => state.chat !== null);

  if (isOpen)
    return (
      <div className="mr-1 flex items-center gap-2">
        <Chip size="sm" variant="soft">
          <HourglassIcon className="size-3.5" />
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
      <HourglassIcon
        className={`max-h-5 min-h-5 max-w-5 min-w-5 ${isChosen ? "text-accent" : ""}`}
      />
    </SidebarHeaderButton>
  );
}
