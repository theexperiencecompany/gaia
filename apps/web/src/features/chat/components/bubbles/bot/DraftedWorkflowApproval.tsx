"use client";

import type { ApprovalRequestData } from "@shared/chat";
import { useMemo } from "react";
import WorkflowDraftCard from "@/features/workflows/components/WorkflowDraftCard";
import { DraftedWorkflowSchema } from "@/features/workflows/utils/draftedWorkflow";
import ApprovalRequestSection from "./ApprovalRequestSection";

interface DraftedWorkflowApprovalProps {
  data: ApprovalRequestData;
  disabled: boolean;
}

/** A create_drafted_workflow approval, shown as the draft card whose modal approves it. */
export default function DraftedWorkflowApproval({
  data,
  disabled,
}: DraftedWorkflowApprovalProps) {
  const parsed = useMemo(
    () => DraftedWorkflowSchema.safeParse(data.args_preview),
    [data.args_preview],
  );
  const pending = data.status === "waiting";

  // Args the tool itself will refuse still get the plain approval card, so they can be declined.
  if (!parsed.success) {
    return pending ? (
      <ApprovalRequestSection data={data} disabled={disabled} />
    ) : null;
  }
  return (
    <WorkflowDraftCard
      draft={parsed.data}
      approval={{
        id: data.approval_id,
        status: data.status,
        action: data.action ?? null,
      }}
    />
  );
}
