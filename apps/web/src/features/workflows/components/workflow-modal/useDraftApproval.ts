"use client";

import type { DraftedWorkflow } from "@shared/api/generated";
import type { Dispatch } from "react";
import { useEffect, useRef } from "react";
import { chatApi } from "@/features/chat/api/chatApi";
import { APPROVAL_COPY } from "@/features/chat/constants/approvalCopy";
import { toast } from "@/lib/toast";
import type { DraftApproval } from "./draftApproval";
import type { WorkflowModalUiAction } from "./modalState";

type ApproveDraft = (args: DraftedWorkflow) => Promise<void>;
type DraftOutcome = "created" | "failed";

/** How an approved draft ended, or null while its workflow is still being created. */
function draftOutcome(
  approval: DraftApproval | undefined,
): DraftOutcome | null {
  if (approval === undefined) return null;
  if (approval.action === "executed") return "created";
  if (approval.action === "failed" || approval.action === "unknown") {
    return "failed";
  }
  // Stopped, expired or withdrawn before it ran: nothing will be created.
  return approval.status === "waiting" || approval.status === "approved"
    ? null
    : "failed";
}

/**
 * Create a drafted workflow by approving its approval with the form's values.
 * The modal stays in its creating phase until the chat screen shows how the approval ended;
 * null when the modal has no approval to decide.
 */
export function useDraftApproval(
  approval: DraftApproval | undefined,
  dispatch: Dispatch<WorkflowModalUiAction>,
  onCreated: () => Promise<void>,
): ApproveDraft | null {
  const submitted = useRef(false);
  const outcome = draftOutcome(approval);

  useEffect(() => {
    if (!submitted.current || outcome === null) return;
    submitted.current = false;
    if (outcome === "created") {
      dispatch({ type: "phase", phase: "success" });
      toast.success("Workflow created successfully!");
      void onCreated();
    } else {
      dispatch({ type: "phase", phase: "error" });
    }
  }, [outcome, dispatch, onCreated]);

  if (approval === undefined) return null;

  return async (args) => {
    try {
      const response = await chatApi.postApprovalDecision(
        approval.approval_id,
        {
          decision: "approve",
          scope: "once",
          args,
        },
      );
      if (!response.success) {
        toast.error(APPROVAL_COPY.alreadyDecided);
        dispatch({ type: "phase", phase: "error" });
        return;
      }
      submitted.current = true;
    } catch {
      toast.error(APPROVAL_COPY.submitFailed);
      dispatch({ type: "phase", phase: "error" });
    }
  };
}
