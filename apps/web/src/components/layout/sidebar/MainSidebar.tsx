"use client";

import { Kbd, Tooltip } from "@heroui/react";
import { BubbleChatAddIcon } from "@icons";
import { usePathname } from "next/navigation";
import { LinkButton } from "@/components/shared/LinkButton";
import SuspenseLoader from "@/components/shared/SuspenseLoader";
import { handleClientChatLinkClick } from "@/features/chat/utils/chatNavigation";
import { prepareNewChat } from "@/features/chat/utils/newChatNavigation";
import { clientLazy } from "@/lib/clientLazy";

const ChatsList = clientLazy(
  () => import("@/components/layout/sidebar/ChatsList"),
);

const IntegrationsSidebar = clientLazy(
  () => import("@/components/layout/sidebar/variants/IntegrationsSidebar"),
);
const SettingsSidebar = clientLazy(
  () => import("@/components/layout/sidebar/variants/SettingsSidebar"),
  <SuspenseLoader size="inline" />,
);
const TodoSidebar = clientLazy(
  () => import("@/components/layout/sidebar/variants/TodoSidebar"),
);
const WorkflowsSidebar = clientLazy(
  () => import("@/components/layout/sidebar/variants/WorkflowsSidebar"),
);

export default function Sidebar() {
  const pathname = usePathname();

  // Determine which sidebar to show based on the current route
  if (pathname.startsWith("/todos")) return <TodoSidebar />;
  if (pathname.startsWith("/workflows")) return <WorkflowsSidebar />;
  if (pathname.startsWith("/settings")) return <SettingsSidebar />;

  // Dashboard - empty sidebar (no chats list)
  if (pathname.startsWith("/dashboard")) {
    return null;
  }

  // Integrations - show integrations sidebar
  if (pathname.startsWith("/integrations")) {
    return <IntegrationsSidebar />;
  }

  // Chat pages (/c and /c/[id]) - show chat sidebar with ChatsList
  return (
    <div>
      <div className="flex w-full justify-center">
        <Tooltip>
          <LinkButton
            variant="nav-accent"
            href="/c"
            prefetch={false}
            onClick={(e) => {
              prepareNewChat();
              handleClientChatLinkClick(e, null);
            }}
            size="sm"
            fullWidth
            className="mb-4 flex justify-start text-sm font-medium"
            data-keyboard-shortcut="create-chat"
          >
            <BubbleChatAddIcon width={18} height={18} />
            New Chat
          </LinkButton>
          <Tooltip.Content placement="right">
            <span className="flex items-center gap-2">
              New Chat
              <Kbd className="text-3xs">C</Kbd>
            </span>
          </Tooltip.Content>
        </Tooltip>
      </div>
      <ChatsList />
    </div>
  );
}
