"use client";

import { Kbd } from "@heroui/react";
import { BubbleChatAddIcon, PinIcon, SearchIcon } from "@icons";
import {
  SidebarHeaderButton,
  SidebarHeaderLink,
} from "@/components/layout/headers/SidebarHeaderButton";
import { TemporaryChatControls } from "@/features/chat/temporary/TemporaryChatControls";
import { prepareNewChat } from "@/features/chat/utils/newChatNavigation";
import { NotificationCenter } from "@/features/notification/components/NotificationCenter";
import { TodoChatBackLink } from "@/features/todo/components/TodoChatBackLink";
import { usePlatform } from "@/hooks/ui/usePlatform";
import { clientLazy } from "@/lib/clientLazy";

// Dev-only model picker: gated on NODE_ENV so production builds tree-shake it
// (along with DEV_MODEL_OPTIONS and HeroUI Select/ListBox) out of ChatHeader.
const ModelSelectorDevControls =
  process.env.NODE_ENV === "development"
    ? clientLazy(
        () => import("@/components/layout/headers/ModelSelectorDevControls"),
      )
    : null;

function preloadCommandMenu() {
  void import("@/features/search/components/CommandMenu");
}

export default function ChatHeader() {
  const { isMac, modifierKeyName } = usePlatform();

  // Command menu is now handled globally in the layout
  // Just trigger it to open via the global keyboard shortcut
  const handleSearchClick = () => {
    // Dispatch a keyboard event to trigger the command menu
    const event = new KeyboardEvent("keydown", {
      key: "k",
      metaKey: isMac,
      ctrlKey: !isMac,
      bubbles: true,
    });
    document.dispatchEvent(event);
  };

  return (
    <div className="flex w-full justify-between">
      <div className="flex items-center">
        <TodoChatBackLink />
      </div>
      <div className="relative ml-auto flex items-center">
        <TemporaryChatControls />
        {ModelSelectorDevControls ? <ModelSelectorDevControls /> : null}
        <SidebarHeaderButton
          onPress={handleSearchClick}
          onHoverStart={preloadCommandMenu}
          onFocus={preloadCommandMenu}
          aria-label="Search"
          tooltip={
            <div className="flex items-center gap-2">
              Search
              <Kbd>
                <Kbd.Abbr keyValue={modifierKeyName} /> K
              </Kbd>
            </div>
          }
        >
          <SearchIcon className="max-h-5 min-h-5 max-w-5 min-w-5" />
        </SidebarHeaderButton>
        <SidebarHeaderLink
          href="/pins"
          aria-label="Pinned Messages"
          tooltip="Pinned Messages"
        >
          <PinIcon className="min-h-5 min-w-5" />
        </SidebarHeaderLink>
        <SidebarHeaderLink
          href="/c"
          onClick={prepareNewChat}
          aria-label="Create new chat"
          tooltip="Create new chat"
        >
          <BubbleChatAddIcon className="min-h-5 min-w-5" />
        </SidebarHeaderLink>
        <NotificationCenter />
      </div>
    </div>
  );
}
