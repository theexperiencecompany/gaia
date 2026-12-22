"use client";

import { Chip } from "@heroui/react";
import { PuzzleIcon } from "@icons";
import type { ToolCallsDataEntryData } from "@shared/api/generated";
import type { ApprovalEnd, ApprovalLabels } from "@shared/chat";
import { approvalLabel } from "@shared/chat";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { useState } from "react";
import { ChevronDown, ShieldAlertIcon } from "@/components/shared/icons";
import { TruncatedText } from "@/components/shared/TruncatedText";
import { CompactMarkdown } from "@/components/ui/CompactMarkdown";
import { InlineTerminal } from "@/features/integrations/components/ConnectorTerminal";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { BashProgramTile } from "./BashProgramTile";
import { HttpMethodChip, HttpRequestTile } from "./HttpRequestTile";
import { OutputTruncatedNote } from "./OutputTruncatedNote";
import {
  type BashFailure,
  deriveToolCallDisplay,
  displayToolOutput,
  expandTransition,
  type ToolCallDisplay,
} from "./toolCallDisplay";

// Shown in place of the running spinner so the tree explains why a step is stuck on HIL approval.
export function WaitingForApprovalPill() {
  return (
    <span className="flex shrink-0 items-center gap-1 text-[11px] font-medium text-amber-400">
      <ShieldAlertIcon width={13} height={13} />
      Waiting for approval
    </span>
  );
}

// A settled decision rides its tool's own row — one place tells the whole story.
// The receipt (execution outcome, denial reason) travels as feedback so the row
// shows not just "Approved" but what the approval did.
export interface ApprovalReceipt extends ApprovalEnd {
  feedback: string | null;
}

interface ApprovalChip {
  label: string;
  color: "success" | "danger" | "warning";
}

const APPROVAL_CHIP: ApprovalLabels<ApprovalChip | null> = {
  pending: null,
  autoApproved: { label: "Auto-approved", color: "success" },
  status: {
    approved: { label: "Approved", color: "success" },
    approved_with_change: { label: "Approved with a change", color: "success" },
    denied: { label: "Denied", color: "danger" },
    expired: { label: "Expired", color: "warning" },
    cancelled: { label: "Cancelled", color: "warning" },
    withdrawn: { label: "Withdrawn", color: "warning" },
  },
  action: {
    executing: { label: "Approved", color: "success" },
    executed: { label: "Executed", color: "success" },
    failed: { label: "Failed", color: "danger" },
    unknown: { label: "Unknown", color: "warning" },
  },
};

function ApprovalOutcomeChip({
  outcome,
}: Readonly<{ outcome: ApprovalReceipt }>) {
  const chip = approvalLabel(outcome, APPROVAL_CHIP);
  if (!chip) return null;
  // flex-1 from a zero basis: the feedback takes only the room the tool's label leaves, so the label never wraps.
  return (
    <span className="ml-2 inline-flex min-w-0 flex-1 items-center gap-1.5">
      <Chip
        size="sm"
        variant="soft"
        color={chip.color}
        className="h-5 shrink-0 text-[10px]"
      >
        {chip.label}
      </Chip>
      {outcome.feedback && (
        <TruncatedText className="text-[10px] text-zinc-500">
          {outcome.feedback}
        </TruncatedText>
      )}
    </span>
  );
}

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
      <div className="relative rounded-lg p-1">
        <div className="absolute inset-0 rounded-lg bg-lime-500/20 backdrop-blur" />
        <PuzzleIcon width={21} height={21} className="relative text-lime-400" />
      </div>
    );
  }
  return (
    <IntegrationIcon
      integrationId={call.tool_category || "general"}
      // An approved call's row is the approval's own, so its terminal says whose command ran.
      iconUrl={call.terminal?.icon_url ?? call.icon_url}
      size={21}
      showBackground
    />
  );
}

function BashFailureLine({ failure }: Readonly<{ failure: BashFailure }>) {
  return (
    <p className="flex min-w-0 items-center gap-1.5 text-[11px] leading-tight text-red-400/80">
      <span className="shrink-0 font-medium">Failed</span>
      {failure.exitCode !== null && (
        <span className="shrink-0">exit {failure.exitCode}</span>
      )}
      {failure.summary && <TruncatedText>{failure.summary}</TruncatedText>}
    </p>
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
    <button
      type="button"
      className={`w-full text-left group/parent ${hasCategoryText || failure ? "min-h-8 flex flex-col justify-center" : "flex items-center min-h-8"} ${hasDetails ? "cursor-pointer" : "cursor-default"}`}
      onClick={() => hasDetails && onToggle()}
    >
      <div className="flex min-w-0 items-center gap-1">
        <TruncatedText
          fullText={bash?.command}
          className={`text-xs font-medium ${failure ? "text-red-400" : "text-zinc-400"} ${hasDetails && !failure ? "group-hover/parent:text-white transition-colors" : ""}`}
        >
          {display.primaryLabel}
        </TruncatedText>
        {bash?.http && <HttpMethodChip method={bash.http.method} />}
        {hasDetails && (
          <ChevronDown
            className={`text-zinc-500 transition-transform duration-200 ${expanded ? "rotate-180" : ""}`}
            width={14}
            height={14}
          />
        )}
        {awaitingApproval && (
          <span className="ml-2">
            <WaitingForApprovalPill />
          </span>
        )}
        {approvalOutcome && <ApprovalOutcomeChip outcome={approvalOutcome} />}
      </div>
      {failure && <BashFailureLine failure={failure} />}
      {hasCategoryText && (
        <p className="text-[11px] text-zinc-600 leading-tight">
          {display.secondaryLabel}
        </p>
      )}
    </button>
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
    <AnimatePresence>
      {expanded && display.hasDetails && (
        <m.div
          layout
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={expandTransition}
          className="overflow-hidden"
        >
          <div className="mt-2 space-y-2 text-[11px] bg-zinc-800/50 rounded-xl p-3 mb-3 w-fit">
            {display.hasInputs && (
              <div className="flex flex-col">
                <span className="text-zinc-500 font-medium mb-1">Input</span>
                <CompactMarkdown content={call.inputs} />
              </div>
            )}
            {display.hasOutput && (
              <div className="flex flex-col">
                <span className="text-zinc-500 font-medium mb-1">Output</span>
                <CompactMarkdown content={displayToolOutput(call)} />
                {call.output_original_length != null && (
                  <OutputTruncatedNote
                    originalLength={call.output_original_length}
                  />
                )}
              </div>
            )}
          </div>
        </m.div>
      )}
    </AnimatePresence>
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
    <div className="flex items-stretch gap-2">
      <div className="flex flex-col items-center self-stretch">
        <div className="min-h-8 min-w-8 flex items-center justify-center shrink-0">
          <ToolCallIcon call={call} display={display} />
        </div>
        {!isLast && <div className="w-px flex-1 bg-zinc-700 min-h-4" />}
      </div>

      <div className="flex-1 min-w-0">
        <ToolCallHeader
          display={display}
          expanded={expanded}
          onToggle={() => setExpanded(!expanded)}
          awaitingApproval={awaitingApproval}
          approvalOutcome={approvalOutcome}
        />
        {call.terminal && (
          <div className="mt-1 mb-3">
            <InlineTerminal
              terminal={call.terminal}
              title={
                call.terminal.connector_name ??
                call.integration_name ??
                display.primaryLabel
              }
            />
          </div>
        )}
        <ToolCallDetails call={call} display={display} expanded={expanded} />
      </div>
    </div>
  );
}
