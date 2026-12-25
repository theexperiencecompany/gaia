import { approvalsApi, toast } from "@card-kit/app";
import { APPROVAL_COPY } from "../chat/approvalCopy";
import type { ApprovalDecision, ApprovalScope } from "../chat/approvals";
import { endAfterDecision } from "../utils/approvalSettle";

interface DecisionNote {
  /** With an approval it is the change, and the work asks again with it instead of running as it stands. */
  feedback?: string;
  scope?: ApprovalScope;
}

/**
 * Sends the user's decision, and tells them when it did not go through.
 * Whether it settled: if not, whatever asked should ask again. The server's screen ends the card.
 */
export async function sendDecision(
  approvalId: string,
  decision: ApprovalDecision,
  { feedback, scope = "once" }: DecisionNote = {},
): Promise<boolean> {
  try {
    const outcome = await approvalsApi.postApprovalDecision(approvalId, {
      decision,
      feedback: feedback?.trim() || undefined,
      scope,
    });
    if (endAfterDecision(decision, outcome) !== null) return true;
    toast.error(APPROVAL_COPY.alreadyDecided);
  } catch {
    toast.error(APPROVAL_COPY.submitFailed);
  }
  return false;
}
