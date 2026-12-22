import type {
  BatchApprovalDecisionPayload,
  BatchApprovalDecisionResponse,
  BatchDecisionOutcome,
} from "./approvals";

/** Why a batch item did not commit — the server's DecisionRefusal (hil_schemas.py). */
export const BATCH_OUTCOME_REASON = {
  ALREADY_DECIDED: "already_decided",
  NOT_FOUND: "not_found",
  ERROR: "error",
} as const;

/** Whether the server took this decision, found one already made, or no longer has the approval: a client lets go of it. */
export const isSettledOutcome = (outcome: BatchDecisionOutcome): boolean =>
  outcome.resolved ||
  outcome.reason === BATCH_OUTCOME_REASON.ALREADY_DECIDED ||
  outcome.reason === BATCH_OUTCOME_REASON.NOT_FOUND;

/** The API decides at most this many approvals in one call. */
const BATCH_LIMIT = 25;

/**
 * Decides any number of approvals, a full batch per call. Batches commit
 * apart, so a failed one comes back as "error" outcomes beside the committed
 * ones; throws only when every batch failed.
 */
export async function decideInBatches(
  { decisions }: BatchApprovalDecisionPayload,
  post: (
    payload: BatchApprovalDecisionPayload,
  ) => Promise<BatchApprovalDecisionResponse>,
): Promise<BatchApprovalDecisionResponse> {
  const batches: BatchApprovalDecisionPayload["decisions"][] = [];
  for (let start = 0; start < decisions.length; start += BATCH_LIMIT)
    batches.push(decisions.slice(start, start + BATCH_LIMIT));
  const results = await Promise.allSettled(
    batches.map((batch) => post({ decisions: batch })),
  );
  const failure = results.find((result) => result.status === "rejected");
  if (failure && results.every((result) => result.status === "rejected"))
    throw failure.reason;
  return {
    outcomes: results.flatMap((result, index) =>
      result.status === "fulfilled"
        ? result.value.outcomes
        : batches[index].map(({ approval_id }) => ({
            approval_id,
            resolved: false,
            reason: BATCH_OUTCOME_REASON.ERROR,
          })),
    ),
  };
}
