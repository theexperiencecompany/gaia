import { Box, Collapse, CompactMarkdown, Paragraph, Press } from "@card-kit";
import { useState } from "react";
import type { ToolCallEntry } from "../../chat";
import { BrainIcon, ChevronDown } from "../brand-icons";
import { surfaceVariants } from "../surface";
import { STEP_ICON_PX } from "./step-icon";
import { ToolCallRow } from "./ToolCallRow";
import type { StepCallbacks } from "./thread.types";

/** A step where the model reasoned, laid out as a tool step is. */
function ThinkingStepRow({
  reasoning,
  isLast,
}: Readonly<{
  reasoning: string;
  isLast: boolean;
}>) {
  const [expanded, setExpanded] = useState(false);

  return (
    <Box className="flex items-stretch gap-2">
      <Box className="flex flex-col items-center self-stretch">
        <Box className="min-h-8 min-w-7 flex items-center justify-center shrink-0">
          <BrainIcon
            width={STEP_ICON_PX}
            height={STEP_ICON_PX}
            className="text-ink-faint"
          />
        </Box>
        {!isLast && <Box className="w-px flex-1 bg-control min-h-2" />}
      </Box>

      <Box className="flex-1 min-w-0">
        <Press
          className="w-full text-left group/think flex items-center min-h-8 cursor-pointer"
          onPress={() => setExpanded((e) => !e)}
        >
          <Box className="flex items-center gap-1">
            <Paragraph className="text-xs font-medium text-ink-faint italic group-hover/think:text-ink-body transition-colors">
              Thinking
            </Paragraph>
            <ChevronDown
              className={`text-ink-ghost transition-transform duration-200 ${expanded ? "rotate-180" : ""}`}
              width={14}
              height={14}
            />
          </Box>
        </Press>

        <Collapse isOpen={expanded}>
          <Box
            className={surfaceVariants({
              tone: "panel",
              size: "sm",
              className: "mt-2 mb-3 w-full sm:w-fit text-2xs text-ink-muted",
            })}
          >
            <CompactMarkdown content={reasoning} />
          </Box>
        </Collapse>
      </Box>
    </Box>
  );
}

/** One step of the thread: a thinking block, or a tool call. */
export function StepRow(
  props: StepCallbacks & { call: ToolCallEntry; isLast: boolean },
) {
  const {
    call,
    pendingApprovalToolCallIds,
    approvalOutcomeByToolCallId,
    ...rowProps
  } = props;
  if ("reasoning" in call) {
    return <ThinkingStepRow reasoning={call.reasoning} isLast={props.isLast} />;
  }
  const awaitingApproval =
    !!call.tool_call_id && pendingApprovalToolCallIds.has(call.tool_call_id);
  const approvalOutcome = call.tool_call_id
    ? approvalOutcomeByToolCallId?.get(call.tool_call_id)
    : undefined;
  return (
    <ToolCallRow
      {...rowProps}
      call={call}
      awaitingApproval={awaitingApproval}
      approvalOutcome={approvalOutcome}
    />
  );
}
