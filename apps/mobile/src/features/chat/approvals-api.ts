import type { ApprovalDecisionResponse } from "@gaia/shared/api/generated";
import {
  type ApprovalDecisionPayload,
  type BatchApprovalDecisionPayload,
  type BatchApprovalDecisionResponse,
  decideInBatches,
} from "@gaia/shared/chat";
import { ApiError, api } from "@/lib/api";

const HTTP_GONE = 410;

export const approvalsApi = {
  postApprovalDecision: async (
    approvalId: string,
    decision: ApprovalDecisionPayload,
  ): Promise<ApprovalDecisionResponse> => {
    try {
      return await api.post(
        `/approvals/${encodeURIComponent(approvalId)}/decision`,
        decision,
      );
    } catch (error) {
      if (error instanceof ApiError && error.status === HTTP_GONE)
        return { success: false, reason: "not_found" };
      throw error;
    }
  },
  postApprovalBatchDecision: (payload: BatchApprovalDecisionPayload) =>
    decideInBatches(payload, (batch) =>
      api.post<BatchApprovalDecisionResponse>(
        "/approvals/batch-decision",
        batch,
      ),
    ),
};
