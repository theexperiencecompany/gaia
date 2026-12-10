import type { ApprovalRequestEntryData } from "@shared/api/generated";

/** The approval a drafted workflow's modal decides, as the chat screen shows it now. */
export type DraftApproval = Pick<
  ApprovalRequestEntryData,
  "approval_id" | "status" | "action"
>;
