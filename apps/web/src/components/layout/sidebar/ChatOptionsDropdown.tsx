"use client";

import { Dropdown } from "@heroui/react";
import {
  Delete02Icon,
  MessageNotificationIcon,
  MoreVerticalIcon,
  PencilEdit02Icon,
  StarIcon,
} from "@icons";
import { type ReactNode, useCallback } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";
import { conversationActions } from "@/services/syncService";

export default function ChatOptionsDropdown({
  chatId,
  chatName,
  starred = false,
  isUnread = false,
  logo2 = false,
  btnChildren = undefined,
  onRequestRename,
  onRequestDelete,
}: Readonly<{
  chatId: string;
  chatName: string;
  starred: boolean | undefined;
  isUnread?: boolean;
  logo2?: boolean;
  btnChildren?: ReactNode;
  onRequestRename?: (chatId: string, chatName: string) => void;
  onRequestDelete?: (chatId: string) => void;
}>) {
  const handleStarToggle = useCallback(async () => {
    try {
      await conversationActions.setStarred(chatId, !starred);
    } catch (error) {
      console.error("Failed to update star", error);
    }
  }, [chatId, starred]);

  const handleReadToggle = useCallback(async () => {
    try {
      await conversationActions.setUnread(chatId, !isUnread);
    } catch (error) {
      console.error("Failed to toggle read status", error);
    }
  }, [chatId, isUnread]);

  const handleRename = useCallback(() => {
    onRequestRename?.(chatId, chatName);
  }, [onRequestRename, chatId, chatName]);

  const handleDelete = useCallback(() => {
    onRequestDelete?.(chatId);
  }, [onRequestDelete, chatId]);

  return (
    <Dropdown className={`group/${chatId} w-fit min-w-fit`}>
      <GaiaButton
        aria-label={btnChildren ? undefined : "Chat options"}
        className="ml-auto"
        isIconOnly={!btnChildren}
        variant={btnChildren ? "default-soft" : "ghost"}
        size="sm"
      >
        {btnChildren}
        {logo2 ? (
          <ChevronDown width={25} />
        ) : (
          <MoreVerticalIcon
            className="w-[20px] min-w-[20px] opacity-0 transition-opacity group-hover/chat-tab:opacity-100 group-focus-within/chat-tab:opacity-100 in-aria-expanded:opacity-100"
            width={20}
          />
        )}
      </GaiaButton>
      <Dropdown.Popover>
        <Dropdown.Menu aria-label="Static Actions">
          <Dropdown.Item id="star" textValue="Star" onAction={handleStarToggle}>
            <div className="flex flex-row items-center justify-start gap-2">
              <StarIcon width={18} height={18} />
              {starred ? "Unstar" : "Star"}
            </div>
          </Dropdown.Item>
          <Dropdown.Item id="edit" textValue="Rename" onAction={handleRename}>
            <div className="flex flex-row items-center justify-start gap-2">
              <PencilEdit02Icon width={18} height={18} />
              Rename
            </div>
          </Dropdown.Item>
          <Dropdown.Item
            id="read"
            textValue={isUnread ? "Mark as read" : "Mark as unread"}
            onAction={handleReadToggle}
          >
            <div className="flex flex-row items-center justify-start gap-2">
              <MessageNotificationIcon width={18} height={18} />
              {isUnread ? "Mark as read" : "Mark as unread"}
            </div>
          </Dropdown.Item>
          <Dropdown.Item
            id="delete"
            variant="danger"
            textValue="Delete"
            onAction={handleDelete}
          >
            <div className="flex flex-row items-center justify-start gap-2">
              <Delete02Icon width={18} height={18} />
              Delete
            </div>
          </Dropdown.Item>
        </Dropdown.Menu>
      </Dropdown.Popover>
    </Dropdown>
  );
}
