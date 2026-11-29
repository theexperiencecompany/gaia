import type { ToolCallEntry } from "@shared/chat";
import type { JSX } from "react";
import { StepRow } from "@/features/chat/components/bubbles/bot/SubagentRow";

const NO_APPROVALS = new Set<string>();
const NO_OUTCOMES = new Map();

/** A tool_calls_data fixture as the chat shows it: one row per call, open for inspection. */
export function GalleryToolCalls({
  calls,
}: {
  calls: readonly ToolCallEntry[];
}): JSX.Element {
  return (
    <div className="max-w-xl">
      {calls.map((call, index) => (
        <StepRow
          key={"tool_call_id" in call ? (call.tool_call_id ?? index) : index}
          call={call}
          isLast={index === calls.length - 1}
          pendingApprovalToolCallIds={NO_APPROVALS}
          approvalOutcomeByToolCallId={NO_OUTCOMES}
        />
      ))}
    </div>
  );
}
