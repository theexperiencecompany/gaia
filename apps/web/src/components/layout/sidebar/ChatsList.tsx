"use client";

import { Input, Label, Modal, TextField } from "@heroui/react";
import { conversationSections } from "@shared/conversation/live";
import { usePathname, useRouter } from "next/navigation";
import {
  type KeyboardEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Press } from "@/components/card-kit/press";
import { ConfirmationDialog } from "@/components/shared/ConfirmationDialog";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";
import { useInfiniteConversations } from "@/features/chat/hooks/useInfiniteConversations";
import { extractConversationIdFromPath } from "@/features/chat/utils/currentConversationId";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";
import { useSyncStatus } from "@/hooks/useBackgroundSync";
import { conversationActions } from "@/services/syncService";
import { useChatStore } from "@/stores/chatStore";
import { ChatTab } from "./ChatTab";

/** Mounted only while confirming a chat deletion so ChatsList needs no router subscription or eager dialog. */
function DeleteChatDialog({
  chatId,
  onClose,
}: Readonly<{ chatId: string; onClose: () => void }>) {
  const router = useRouter();
  const handleConfirm = useCallback(async () => {
    onClose();
    try {
      router.push("/c");
      await conversationActions.remove(chatId);
    } catch (error) {
      console.error("Failed to delete chat", error);
    }
  }, [chatId, onClose, router]);

  return (
    <ConfirmationDialog
      isOpen
      title="Delete Chat"
      message="Are you sure you want to delete this chat? This action cannot be undone."
      confirmText="Delete"
      cancelText="Cancel"
      variant="destructive"
      onConfirm={handleConfirm}
      onCancel={onClose}
    />
  );
}

export default function ChatsList() {
  const pathname = usePathname();
  const [renamingChat, setRenamingChat] = useState<{
    id: string;
    name: string;
  } | null>(null);
  const [deletingChatId, setDeletingChatId] = useState<string | null>(null);
  const [newName, setNewName] = useState("");
  const { initialSyncCompleted } = useSyncStatus();
  const { loadMoreConversations, isLoadingMore, hasMore, totalPages } =
    useInfiniteConversations();

  // Sentinel element ref for IntersectionObserver
  const sentinelRef = useRef<HTMLDivElement>(null);

  const conversations = useChatStore((state) => state.conversations);
  const sections = useMemo(
    () => conversationSections(conversations),
    [conversations],
  );

  // Derive active conversation id once for the whole list so switching chats
  // re-renders only the 2 rows whose isActive changed instead of all N rows.
  const activeConvoId = useMemo(
    () => extractConversationIdFromPath(pathname) ?? null,
    [pathname],
  );

  const handleRequestRename = useCallback(
    (chatId: string, chatName: string) => {
      setRenamingChat({ id: chatId, name: chatName });
      setNewName(chatName);
    },
    [],
  );

  const closeRenameModal = useCallback(() => {
    setRenamingChat(null);
    setNewName("");
  }, []);

  const handleSaveRename = useCallback(async () => {
    if (!renamingChat || !newName) return;
    try {
      await conversationActions.rename(renamingChat.id, newName);
      closeRenameModal();
    } catch (error) {
      console.error("Failed to update chat name", error);
    }
  }, [renamingChat, newName, closeRenameModal]);

  const handleRequestDelete = useCallback((chatId: string) => {
    setDeletingChatId(chatId);
  }, []);

  const closeDeleteModal = useCallback(() => {
    setDeletingChatId(null);
  }, []);

  // Show loading only when there are no cached conversations and hydration hasn't completed
  const isLoading = conversations.length === 0 && !initialSyncCompleted;

  // Every section starts expanded; only the ones the user closed stay closed.
  const [collapsedSections, setCollapsedSections] = useState<Set<string>>(
    () => new Set(),
  );
  const toggleSection = useCallback((label: string) => {
    setCollapsedSections((prev) => {
      const next = new Set(prev);
      if (next.has(label)) next.delete(label);
      else next.add(label);
      return next;
    });
  }, []);

  // Direct scroll listener for infinite scroll - throttled with requestAnimationFrame
  useEffect(() => {
    // Skip if still loading (sentinel not rendered yet)
    if (isLoading) return;

    // Find the scrollable parent (SidebarContent with overflow-auto)
    const sentinel = sentinelRef.current;
    if (!sentinel) return;

    let scrollContainer: HTMLElement | null = sentinel.parentElement;
    while (scrollContainer) {
      const style = window.getComputedStyle(scrollContainer);
      if (style.overflowY === "auto" || style.overflowY === "scroll") {
        break;
      }
      scrollContainer = scrollContainer.parentElement;
    }

    if (!scrollContainer) return;

    let ticking = false;

    const handleScroll = () => {
      if (ticking) return;

      ticking = true;
      requestAnimationFrame(() => {
        const { scrollTop, scrollHeight, clientHeight } = scrollContainer!;
        const distanceFromBottom = scrollHeight - scrollTop - clientHeight;

        if (distanceFromBottom < 100 && hasMore && !isLoadingMore) {
          loadMoreConversations();
        }
        ticking = false;
      });
    };

    scrollContainer.addEventListener("scroll", handleScroll, { passive: true });

    // Check immediately in case we're already near bottom
    handleScroll();

    return () => {
      scrollContainer?.removeEventListener("scroll", handleScroll);
    };
  }, [isLoading, hasMore, isLoadingMore, loadMoreConversations]);

  return (
    <>
      {isLoading ? (
        <div className="flex items-center justify-center p-10">
          <MascotSpinner size="compact" />
        </div>
      ) : (
        <>
          <div className="w-full p-0">
            {sections.map(({ label, conversations: chats }) => {
              const isOpen = !collapsedSections.has(label);
              return (
                <div
                  key={label}
                  className="my-1 flex min-h-fit w-full flex-col items-start justify-start overflow-hidden py-1"
                >
                  <Press
                    aria-expanded={isOpen}
                    onPress={() => toggleSection(label)}
                    className="flex w-full cursor-pointer items-center justify-between gap-2 rounded-md px-2 pt-0 pb-1 text-left text-xs font-normal text-ink-ghost transition-colors hover:text-ink-faint focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    <span>{label}</span>
                    <ChevronDown
                      className={`size-3.5 shrink-0 transition-transform duration-150 ${isOpen ? "rotate-180" : ""}`}
                    />
                  </Press>
                  {isOpen && (
                    <div className="flex w-full flex-col gap-1">
                      {chats.map((conversation) => (
                        <ChatTab
                          key={conversation.id}
                          id={conversation.id}
                          name={conversation.description || conversation.title}
                          starred={conversation.starred ?? false}
                          selection={
                            conversation.id === activeConvoId
                              ? "active"
                              : "idle"
                          }
                          isSystemGenerated={
                            conversation.isSystemGenerated ?? false
                          }
                          systemPurpose={
                            conversation.systemPurpose ?? undefined
                          }
                          isUnread={conversation.isUnread ?? false}
                          hasPendingApproval={conversation.awaitingApproval}
                          onRequestRename={handleRequestRename}
                          onRequestDelete={handleRequestDelete}
                        />
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          {/* Sentinel element for IntersectionObserver - detects when user scrolls near bottom */}
          <div ref={sentinelRef} className="h-1" aria-hidden="true" />

          {/* Loading indicator for infinite scroll */}
          {isLoadingMore && (
            <div className="flex items-center justify-center py-4">
              <MascotSpinner size="compact" />
            </div>
          )}

          {/* End of list indicator - only show when there were multiple pages */}
          {!hasMore && totalPages > 1 && conversations.length > 0 && (
            <div className="py-4 text-center text-xs text-ink-faint">
              You&apos;re all caught up
            </div>
          )}
        </>
      )}

      {/* One shared rename modal and delete dialog for the entire list, mounted only when active. */}
      {renamingChat && (
        <Modal isOpen onOpenChange={closeRenameModal}>
          <Modal.Backdrop>
            <Modal.Container>
              <Modal.Dialog>
                <Modal.CloseTrigger aria-label="Close" />
                <Modal.Header>
                  <Modal.Heading>Rename Conversation</Modal.Heading>
                </Modal.Header>
                <Modal.Body>
                  <TextField value={newName} onChange={setNewName}>
                    <Label>
                      <div className="space-x-1 text-xs">
                        <span>Previous Name:</span>
                        <span className="text-danger">{renamingChat.name}</span>
                      </div>
                    </Label>
                    <Input
                      placeholder="Enter new chat name"
                      type="text"
                      variant="secondary"
                      onKeyDown={(e: KeyboardEvent<HTMLInputElement>) => {
                        if (e.nativeEvent.isComposing) return;
                        if (e.key === "Enter") void handleSaveRename();
                      }}
                    />
                  </TextField>
                </Modal.Body>
                <Modal.Footer>
                  <GaiaButton variant="ghost" onPress={closeRenameModal}>
                    Cancel
                  </GaiaButton>
                  <GaiaButton onPress={handleSaveRename} variant="primary">
                    Save
                  </GaiaButton>
                </Modal.Footer>
              </Modal.Dialog>
            </Modal.Container>
          </Modal.Backdrop>
        </Modal>
      )}

      {deletingChatId && (
        <DeleteChatDialog chatId={deletingChatId} onClose={closeDeleteModal} />
      )}
    </>
  );
}
