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
          key={"reasoning" in call ? call.reasoning : call.tool_call_id}
          call={call}
          isLast={index === calls.length - 1}
          pendingApprovalToolCallIds={NO_APPROVALS}
          approvalOutcomeByToolCallId={NO_OUTCOMES}
        />
      ))}
    </div>
  );
}
