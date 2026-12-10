import type { ActionResult } from "@shared/api/generated";

/** The approval a drafted workflow's modal decides, as the chat screen shows it now. */
export interface DraftApproval {
  id: string;
  pending: boolean;
  action: ActionResult | null;
}
