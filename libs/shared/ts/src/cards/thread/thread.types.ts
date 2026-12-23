import type { ApprovalEnd, SubagentGroupData } from "../../chat";

/** A settled decision and what came of it; it rides its tool's own row. */
export interface ApprovalReceipt extends ApprovalEnd {
  feedback: string | null;
}

export interface StepCallbacks {
  /** tool_call_ids blocked on a pending approval. */
  pendingApprovalToolCallIds: ReadonlySet<string>;
  /** Settled approvals by tool_call_id. */
  approvalOutcomeByToolCallId?: ReadonlyMap<string, ApprovalReceipt>;
}

/** A subagent group as the server's timeline gives it: its hand-off's task and result, and a key per call. */
export interface EnrichedSubagentGroup extends SubagentGroupData {
  handoff_input?: string;
  handoff_output?: string;
  /** Set when the server cut handoff_output: how many characters the result was. */
  handoff_output_original_length?: number;
  /** One stable React key per entry of tool_calls, in order. */
  step_keys: string[];
  nested_subagents: EnrichedSubagentGroup[];
}
