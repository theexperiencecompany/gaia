import {
  Box,
  Collapse,
  CompactMarkdown,
  IntegrationIcon,
  Paragraph,
  Press,
  Text,
  TruncatedText,
} from "@card-kit";
import { InlineTerminal } from "@card-kit/app";
import { PuzzleIcon } from "@icons";
import { useState } from "react";
import type { ToolCallsDataEntryData } from "../../api/generated";
import { ChevronDown } from "../brand-icons";
import { surfaceVariants } from "../surface";
import { ApprovalOutcomeChip, WaitingForApprovalPill } from "./approval-marks";
import { BashProgramTile } from "./BashProgramTile";
import { HttpMethodChip, HttpRequestTile } from "./HttpRequestTile";
import { OutputTruncatedNote } from "./OutputTruncatedNote";
import { STEP_ICON_PX } from "./step-icon";
import type { ApprovalReceipt } from "./thread.types";
import {
  type BashFailure,
  deriveToolCallDisplay,
  displayToolOutput,
  type ToolCallDisplay,
} from "./tool-call-display";

function ToolCallIcon({
  call,
  display,
}: Readonly<{
  call: ToolCallsDataEntryData;
  display: ToolCallDisplay;
}>) {
  if (display.bash?.http) {
    return <HttpRequestTile http={display.bash.http} />;
  }
  if (display.bash) {
    return (
      <BashProgramTile
        program={display.bash.program}
        iconProgram={display.bash.iconProgram}
      />
    );
  }
  if (display.skillLabel) {
    return (
      <Box className="rounded-lg bg-success-soft p-1">
        <PuzzleIcon
          width={STEP_ICON_PX}
          height={STEP_ICON_PX}
          className="text-success"
        />
      </Box>
    );
  }
  return (
    <IntegrationIcon
      integrationId={call.tool_category || "general"}
      // An approved call's row is the approval's own, so its terminal says whose command ran.
      iconUrl={call.terminal?.icon_url ?? call.icon_url}
      size={STEP_ICON_PX}
      showBackground
    />
  );
}

function BashFailureLine({ failure }: Readonly<{ failure: BashFailure }>) {
  return (
    <Box className="flex min-w-0 items-center gap-1.5 text-2xs leading-tight text-danger">
      <Text className="shrink-0 font-medium">Failed</Text>
      {failure.exitCode !== null && (
        <Text className="shrink-0">exit {failure.exitCode}</Text>
      )}
      {failure.summary && <TruncatedText>{failure.summary}</TruncatedText>}
    </Box>
  );
}

function ToolCallHeader({
  display,
  expanded,
  onToggle,
  awaitingApproval,
  approvalOutcome,
}: Readonly<{
  display: ToolCallDisplay;
  expanded: boolean;
  onToggle: () => void;
  awaitingApproval: boolean;
  approvalOutcome?: ApprovalReceipt;
}>) {
  const { hasCategoryText, hasDetails, bash } = display;
  const failure = bash?.failure ?? null;
  return (
    <Press
      className={`w-full text-left group/parent ${hasCategoryText || failure ? "min-h-8 flex flex-col justify-center" : "flex items-center min-h-8"} ${hasDetails ? "cursor-pointer" : "cursor-default"}`}
      aria-expanded={hasDetails ? expanded : undefined}
      onPress={() => hasDetails && onToggle()}
    >
      <Box className="flex min-w-0 items-center gap-1">
        <TruncatedText
          fullText={bash?.command}
          className={`text-xs font-medium ${failure ? "text-danger" : "text-ink-muted"} ${hasDetails && !failure ? "group-hover/parent:text-ink-strong transition-colors" : ""}`}
        >
          {display.primaryLabel}
        </TruncatedText>
        {bash?.http && <HttpMethodChip method={bash.http.method} />}
        {hasDetails && (
          <ChevronDown
            className={`text-ink-faint transition-transform duration-200 ${expanded ? "rotate-180" : ""}`}
            width={14}
            height={14}
          />
        )}
        {awaitingApproval && (
          <Box className="ml-2">
            <WaitingForApprovalPill />
          </Box>
        )}
        {approvalOutcome && <ApprovalOutcomeChip outcome={approvalOutcome} />}
      </Box>
      {failure && <BashFailureLine failure={failure} />}
      {hasCategoryText && (
        <Paragraph className="text-2xs text-ink-ghost leading-tight">
          {display.secondaryLabel}
        </Paragraph>
      )}
    </Press>
  );
}

function ToolCallDetails({
  call,
  display,
  expanded,
}: Readonly<{
  call: ToolCallsDataEntryData;
  display: ToolCallDisplay;
  expanded: boolean;
}>) {
  return (
    <Collapse isOpen={expanded && display.hasDetails}>
      <Box
        className={surfaceVariants({
          tone: "panel",
          size: "sm",
          className: "mt-2 space-y-2 text-2xs mb-3 w-full sm:w-fit",
        })}
      >
        {display.hasInputs && (
          <Box className="flex flex-col">
            <Text className="text-ink-faint font-medium mb-1">Input</Text>
            <CompactMarkdown content={call.inputs} />
          </Box>
        )}
        {display.hasOutput && (
          <Box className="flex flex-col">
            <Text className="text-ink-faint font-medium mb-1">Output</Text>
            <CompactMarkdown content={displayToolOutput(call)} />
            {call.output_original_length != null && (
              <OutputTruncatedNote
                originalLength={call.output_original_length}
              />
            )}
          </Box>
        )}
      </Box>
    </Collapse>
  );
}

export function ToolCallRow({
  call,
  isLast,
  awaitingApproval,
  approvalOutcome,
}: Readonly<{
  call: ToolCallsDataEntryData;
  isLast: boolean;
  awaitingApproval: boolean;
  approvalOutcome?: ApprovalReceipt;
}>) {
  const [expanded, setExpanded] = useState(false);
  const display = deriveToolCallDisplay(call);

  return (
    <Box className="step-row flex items-stretch gap-2">
      <Box className="flex flex-col items-center self-stretch">
        <Box className="step-icon min-h-8 min-w-7 flex items-center justify-center shrink-0">
          <ToolCallIcon call={call} display={display} />
        </Box>
        {!isLast && <Box className="w-px flex-1 bg-control min-h-2" />}
      </Box>

      <Box className="flex-1 min-w-0">
        <ToolCallHeader
          display={display}
          expanded={expanded}
          onToggle={() => setExpanded(!expanded)}
          awaitingApproval={awaitingApproval}
          approvalOutcome={approvalOutcome}
        />
        {call.terminal && (
          <Box className="mt-1 mb-3">
            <InlineTerminal
              terminal={call.terminal}
              title={
                call.terminal.connector_name ??
                call.integration_name ??
                display.primaryLabel
              }
            />
          </Box>
        )}
        <ToolCallDetails call={call} display={display} expanded={expanded} />
      </Box>
    </Box>
  );
}
