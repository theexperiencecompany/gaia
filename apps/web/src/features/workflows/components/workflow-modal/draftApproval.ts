import type { ActionResult, ApprovalStatus } from "@shared/api/generated";

/** The approval a drafted workflow's modal decides, as the chat screen shows it now. */
export interface DraftApproval {
  id: string;
  status: ApprovalStatus;
  action: ActionResult | null;
}
