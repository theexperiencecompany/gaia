"use client";

import type { DraftedWorkflow } from "@shared/api/generated";
import type { Dispatch } from "react";
import { useEffect, useState } from "react";
import { chatApi } from "@/features/chat/api/chatApi";
import { APPROVAL_COPY } from "@/features/chat/constants/approvalCopy";
import { toast } from "@/lib/toast";
import type { DraftApproval } from "./draftApproval";
import type { WorkflowModalUiAction } from "./modalState";

type ApproveDraft = (args: DraftedWorkflow) => Promise<void>;

/**
 * Create a drafted workflow by approving its approval with the form's values.
 * The modal stays in its creating phase until the chat screen shows the action ran;
 * null when the modal has no approval to decide.
 */
export function useDraftApproval(
  approval: DraftApproval | undefined,
  dispatch: Dispatch<WorkflowModalUiAction>,
  onCreated: () => Promise<void>,
): ApproveDraft | null {
  const [awaitingAction, setAwaitingAction] = useState(false);
  const action = approval?.action ?? null;

  useEffect(() => {
    if (!awaitingAction) return;
    if (action === "executed") {
      setAwaitingAction(false);
      dispatch({ type: "phase", phase: "success" });
      toast.success("Workflow created successfully!");
      void onCreated();
    } else if (action === "failed" || action === "unknown") {
      setAwaitingAction(false);
      dispatch({ type: "phase", phase: "error" });
    }
  }, [awaitingAction, action, dispatch, onCreated]);

  if (approval === undefined) return null;

  return async (args) => {
    try {
      const response = await chatApi.postApprovalDecision(approval.id, {
        decision: "approve",
        scope: "once",
        args,
      });
      if (!response.success) {
        toast.error(APPROVAL_COPY.alreadyDecided);
        dispatch({ type: "phase", phase: "error" });
        return;
      }
      setAwaitingAction(true);
    } catch {
      toast.error(APPROVAL_COPY.submitFailed);
      dispatch({ type: "phase", phase: "error" });
    }
  };
}
