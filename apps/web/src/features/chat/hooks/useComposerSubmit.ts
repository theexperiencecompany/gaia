"use client";

import type React from "react";

import { useCalendarEventSelection } from "@/features/chat/hooks/useCalendarEventSelection";
import { sendMessage } from "@/features/chat/live/sendMessage";
import { useIsPaid } from "@/features/pricing/hooks/useIsPaid";
import {
  useComposerFiles,
  useComposerIsUploading,
  useComposerModeSelection,
  useComposerTextActions,
  useInputText,
  useReplyToMessage,
} from "@/stores/composerStore";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";

interface UseComposerSubmitParams {
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
  scrollToBottom: () => void;
}

/**
 * Sending a chat message from the composer: the guards (pending uploads,
 * empty input), dispatch and post-send cleanup, plus the
 * Enter/Escape keyboard contract on the input.
 */
export function useComposerSubmit({
  inputRef,
  scrollToBottom,
}: UseComposerSubmitParams) {
  const inputText = useInputText();
  const { clearInputText } = useComposerTextActions();
  const {
    selectedTool,
    selectedToolCategory,
    setSelectedTool,
    setSelectedToolCategory,
    clearToolSelection,
  } = useComposerModeSelection();
  const { uploadedFiles, uploadedFileData, clearAllFiles } = useComposerFiles();
  const isUploadingFiles = useComposerIsUploading();
  const { selectedCalendarEvent, clearSelectedCalendarEvent } =
    useCalendarEventSelection();
  const { replyToMessage, clearReplyToMessage } = useReplyToMessage();
  const { isPaid, isUnknown: isSubscriptionStatusUnknown } = useIsPaid();
  const openUpgradeModal = useUpgradeModalStore((s) => s.openModal);

  const handleFormSubmit = (e?: React.FormEvent<HTMLFormElement>) => {
    if (e) e.preventDefault();

    // Hold the send until every attachment has finished uploading, otherwise the
    // message goes out before its file data is ready and the attachment is lost.
    if (isUploadingFiles) return;

    // Only prevent submission if there's no text AND no files AND no selected tool AND no selected calendar event
    if (
      !inputText &&
      uploadedFiles.length === 0 &&
      !selectedTool &&
      !selectedCalendarEvent
    ) {
      return;
    }

    // GAIA is paid-only: block send with the paywall unless subscription
    // status is unknown (cold cache / rehydrating), in which case let it
    // proceed — the send route's 402 is the backstop.
    if (!isSubscriptionStatusUnknown && !isPaid) {
      openUpgradeModal(undefined, { source: "composer_submit" });
      return;
    }
    sendMessage(inputText, {
      files: uploadedFileData,
      selected_tool: selectedTool ?? null,
      tool_category: selectedToolCategory ?? null,
      selected_calendar_event: selectedCalendarEvent,
      reply_to_message: replyToMessage,
    }).catch((error) => {
      console.error("Chat send failed", error);
    });
    clearInputText();
    clearAllFiles();
    clearToolSelection();
    clearSelectedCalendarEvent();
    clearReplyToMessage();

    if (inputRef) inputRef.current?.focus();
    scrollToBottom();
  };

  const handleRemoveSelectedTool = () => {
    setSelectedTool(null);
    setSelectedToolCategory(null);
  };

  const handleKeyDown: React.KeyboardEventHandler<HTMLInputElement> = (
    event,
  ) => {
    // Enter always submits, also while GAIA is busy: the server folds it into the conversation.
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      handleFormSubmit();
    }

    // ComposerInput only forwards keys the open slash-command dropdown did not consume
    if (event.key === "Escape") {
      // If there's a selected tool, remove it
      if (selectedTool) {
        event.preventDefault();
        handleRemoveSelectedTool();
      }
      // If there's a reply-to message, clear it
      else if (replyToMessage) {
        event.preventDefault();
        clearReplyToMessage();
      }
    }
  };

  return { handleFormSubmit, handleRemoveSelectedTool, handleKeyDown };
}
