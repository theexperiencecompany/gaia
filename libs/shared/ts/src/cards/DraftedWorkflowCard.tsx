import { useMemo } from "react";
import type { ApprovalRequestData } from "../chat";
import { ApprovalRequestCard } from "./ApprovalRequestCard";
import { WorkflowDraftCard } from "./WorkflowDraftCard";
import { DraftedWorkflowSchema } from "./workflow-draft";

interface DraftedWorkflowCardProps {
  data: ApprovalRequestData;
  disabled: boolean;
}

/** A create_drafted_workflow approval, shown as the draft card whose modal approves it. */
export function DraftedWorkflowCard({
  data,
  disabled,
}: Readonly<DraftedWorkflowCardProps>) {
  const parsed = useMemo(
    () => DraftedWorkflowSchema.safeParse(data.args_preview),
    [data.args_preview],
  );
  const pending = data.status === "waiting";

  // Args the tool itself will refuse still get the plain approval card, so they can be declined.
  if (!parsed.success) {
    return pending ? (
      <ApprovalRequestCard data={data} disabled={disabled} />
    ) : null;
  }
  return <WorkflowDraftCard draft={parsed.data} approval={data} />;
}
