"use client";
import { Mail01Icon, StarIcon } from "@icons";
import { DISPLAY_STATE } from "@shared/conversation";
import React, { memo } from "react";
import { GaiaIcon } from "@/components/shared/icons";
import { LinkButton } from "@/components/shared/LinkButton";
import { SystemPurpose } from "@/features/chat/api/chatApi";
import { useConversationDisplay } from "@/features/chat/live/useLiveChat";
import { handleClientChatLinkClick } from "@/features/chat/utils/chatNavigation";
import ChatOptionsDropdown from "./ChatOptionsDropdown";

const ICON_WIDTH = "20";
const ICON_SIZE = "w-4.25 min-w-4.25";

interface ChatTabProps {
  name: string;
  id: string;
  starred: boolean | undefined;
  selection?: "active" | "idle";
  isSystemGenerated?: boolean;
  systemPurpose?: SystemPurpose;
  isUnread?: boolean;
  // Persisted counterpart of the transient awaiting-approval pulse: a
  // background run's card survives reloads, where stream state does not.
  hasPendingApproval?: boolean;
  onRequestRename?: (chatId: string, chatName: string) => void;
  onRequestDelete?: (chatId: string) => void;
}

// Memoized: the sidebar lists every conversation, and a send or chat switch
// must re-render only the rows whose props changed, never the whole list.
export const ChatTab = memo(function ChatTab({
  name,
  id,
  starred,
  selection = "idle",
  isSystemGenerated = false,
  systemPurpose,
  isUnread = false,
  hasPendingApproval = false,
  onRequestRename,
  onRequestDelete,
}: ChatTabProps) {
  const isActive = selection === "active";
  // Live for a conversation open on this device; hasPendingApproval covers the rest.
  const display = useConversationDisplay(id);
  const showApprovalDot =
    display === DISPLAY_STATE.AWAITING_APPROVAL || hasPendingApproval;
  const isBusy = display !== DISPLAY_STATE.IDLE || showApprovalDot;

  const getIcon = () => {
    const iconProps = {
      width: ICON_WIDTH,
      style: { minWidth: ICON_WIDTH },
    };

    if (isSystemGenerated) {
      if (systemPurpose === SystemPurpose.EMAIL_PROCESSING)
        return <Mail01Icon {...iconProps} />;

      return <GaiaIcon {...iconProps} />;
    }

    if (starred) return <StarIcon className={ICON_SIZE} {...iconProps} />;

    return undefined;
  };

  const icon = getIcon();
  const readTone = isActive ? "body" : "muted";

  return (
    <div className="group/chat-tab relative z-0 flex [content-visibility:auto] [contain-intrinsic-size:auto_32px]">
      <LinkButton
        href={`/c/${id}`}
        prefetch={false}
        onClick={(e) => {
          handleClientChatLinkClick(e, id);
        }}
        className={`w-full justify-start font-light text-sm ${isUnread ? "font-normal" : ""}`}
        size="sm"
        inset="tight"
        tone={isUnread ? "strong" : readTone}
        hoverTone={isUnread || isActive ? "none" : "body"}
        variant={isActive ? "nav-active" : "nav"}
      >
        {icon &&
          React.cloneElement(icon, {
            width: 18,
            height: 18,
          })}
        <div className="flex w-full items-center justify-start gap-2">
          {/* Streaming indicator — amber when blocked on your approval, else
              the blue "actively streaming" pulse. */}
          {isBusy && (
            <div
              className={`size-2 shrink-0 rounded-full animate-pulse ${showApprovalDot ? "bg-warning" : "bg-accent"}`}
              title={
                showApprovalDot ? "Waiting for your approval" : "Streaming..."
              }
            />
          )}
          {/* Unread indicator */}
          {!isBusy && isUnread && (
            <div className="size-2.5 shrink-0 rounded-full bg-accent" />
          )}
          {/* min-w-0 + truncate so a long title shrinks/ellipsizes instead of
              squeezing the fixed-size indicator dot out of view. */}
          <span className="min-w-0 truncate">{name.replace('"', "")}</span>
        </div>
      </LinkButton>

      <div className="absolute right-0">
        <ChatOptionsDropdown
          chatId={id}
          chatName={name}
          starred={starred}
          isUnread={isUnread}
          onRequestRename={onRequestRename}
          onRequestDelete={onRequestDelete}
        />
      </div>
    </div>
  );
});
