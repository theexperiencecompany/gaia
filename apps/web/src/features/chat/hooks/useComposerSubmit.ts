"use client";

import type React from "react";
import { useCallback, useEffect, useRef } from "react";

import { sendMessage } from "@/features/chat/live/sendMessage";
import { useIsPaid } from "@/features/pricing/hooks/useIsPaid";
import { useComposerStore } from "@/stores/composerStore";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";

interface UseComposerSubmitParams {
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
  scrollToBottom: () => void;
}

/**
 * Sending a chat message from the composer: the guards (workflow auto-send,
 * pending uploads, empty input), dispatch and post-send cleanup, plus the
 * Enter/Escape keyboard contract on the input.
 *
 * Reads draft/selection state imperatively at submit/Escape time so typing
 * never re-renders the composer root or toolbar.
 */
export function useComposerSubmit({
  inputRef,
  scrollToBottom,
}: UseComposerSubmitParams) {
  const { isPaid, isUnknown: isSubscriptionStatusUnknown } = useIsPaid();
  const billingRef = useRef({ isPaid, isSubscriptionStatusUnknown });
  useEffect(() => {
    billingRef.current = { isPaid, isSubscriptionStatusUnknown };
  }, [isPaid, isSubscriptionStatusUnknown]);

  const handleFormSubmit = useCallback(
    (e?: React.FormEvent<HTMLFormElement>) => {
      if (e) e.preventDefault();

      const state = useComposerStore.getState();

      // Prevent double execution when workflow is auto-sending
      if (state.workflowAutoSend) return;

      // Hold the send until every attachment has finished uploading, otherwise the
      // message goes out before its file data is ready and the attachment is lost.
      if (state.uploadedFiles.some((file) => file.isUploading)) return;

      // Only prevent submission if there's no text AND no files AND no selected tool AND no selected workflow AND no selected calendar event
      if (
        !state.inputText &&
        state.uploadedFiles.length === 0 &&
        !state.selectedTool &&
        !state.selectedWorkflow &&
        !state.selectedCalendarEvent
      ) {
        return;
      }

      // GAIA is paid-only: block send with the paywall unless subscription
      // status is unknown (cold cache / rehydrating), in which case let it
      // proceed — the send route's 402 is the backstop.
      const {
        isPaid: currentlyPaid,
        isSubscriptionStatusUnknown: statusUnknown,
      } = billingRef.current;
      if (!statusUnknown && !currentlyPaid) {
        useUpgradeModalStore
          .getState()
          .openModal(undefined, { source: "composer_submit" });
        return;
      }
      sendMessage(state.inputText, {
        files: state.uploadedFileData,
        selected_tool: state.selectedTool ?? null,
        tool_category: state.selectedToolCategory ?? null,
        selected_workflow: state.selectedWorkflow,
        selected_calendar_event: state.selectedCalendarEvent,
        reply_to_message: state.replyToMessage,
      }).catch((error) => {
        console.error("Chat send failed", error);
      });
      state.clearInputText();
      state.clearAllFiles();
      state.clearToolSelection();
      state.clearSelectedWorkflow();
      state.clearSelectedCalendarEvent();
      state.clearReplyToMessage();

      if (inputRef) inputRef.current?.focus();
      scrollToBottom();
    },
    [inputRef, scrollToBottom],
  );

  const handleRemoveSelectedTool = useCallback(() => {
    const state = useComposerStore.getState();
    state.setSelectedTool(null);
    state.setSelectedToolCategory(null);
  }, []);

  const handleKeyDown: React.KeyboardEventHandler<HTMLInputElement> =
    useCallback(
      (event) => {
        // Enter always submits, also while GAIA is busy: the server folds it into the conversation.
        if (event.key === "Enter" && !event.shiftKey) {
          event.preventDefault();
          handleFormSubmit();
        }

        // ComposerInput only forwards keys the open slash-command dropdown did not consume
        if (event.key === "Escape") {
          const state = useComposerStore.getState();
          // If there's a selected tool, remove it
          if (state.selectedTool) {
            event.preventDefault();
            handleRemoveSelectedTool();
          }
          // If there's a selected workflow, clear it
          else if (state.selectedWorkflow) {
            event.preventDefault();
            state.clearSelectedWorkflow();
          }
          // If there's a reply-to message, clear it
          else if (state.replyToMessage) {
            event.preventDefault();
            state.clearReplyToMessage();
          }
        }
      },
      [handleFormSubmit, handleRemoveSelectedTool],
    );

  return { handleFormSubmit, handleRemoveSelectedTool, handleKeyDown };
}
