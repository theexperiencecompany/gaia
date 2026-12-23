"use client";

import { useEffect } from "react";
import { sendMessage } from "@/features/chat/live/sendMessage";
import { useIsPaid } from "@/features/pricing/hooks/useIsPaid";
import { useComposerStore } from "@/stores/composerStore";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";

const WORKFLOW_RUN_TEXT = "Run this workflow";

/**
 * Runs a workflow the user picked outside the composer (sidebar, workflow
 * page) as a real chat turn.
 *
 * Hosted at ChatPage, not Composer: ChatPage is memoized and never
 * remounts, while Composer remounts across the NewChatLayout ->
 * ChatWithMessages switch (hasMessages flipping true), which would cancel a send that is about to go.
 */
export const useWorkflowAutoSend = (): void => {
  const selectedWorkflow = useComposerStore((s) => s.selectedWorkflow);
  const autoSend = useComposerStore((s) => s.workflowAutoSend);
  const { isPaid, isUnknown: isSubscriptionStatusUnknown } = useIsPaid();
  const openUpgradeModal = useUpgradeModalStore((s) => s.openModal);
  useEffect(() => {
    if (!(selectedWorkflow && autoSend)) return;

    const workflow = selectedWorkflow;

    // Clearing the selection is what makes each one send once. It happens in the deferred
    // callback: in the effect body it would re-render first and cancel the send.
    const sendTimer = setTimeout(() => {
      useComposerStore.getState().clearSelectedWorkflow();

      // GAIA is paid-only: useComposerSubmit's pre-check never runs for this
      // path (handleFormSubmit returns early on `autoSend`), so this is the
      // one gate — while unknown, proceed since the backend's 402 is the backstop.
      if (!isSubscriptionStatusUnknown && !isPaid) {
        openUpgradeModal(undefined, { source: "workflow_autosend" });
        return;
      }

      sendMessage(WORKFLOW_RUN_TEXT, {
        selected_workflow: workflow,
        conversationId: null,
      }).catch((error) => {
        console.error("Workflow auto-send failed", error);
      });
    }, 0);

    // Supersede semantics: a genuinely NEW selection replaces the pending
    // send; genuine unmount cancels it (master's own behavior).
    return () => clearTimeout(sendTimer);
  }, [
    selectedWorkflow,
    autoSend,
    isPaid,
    isSubscriptionStatusUnknown,
    openUpgradeModal,
  ]);
};
