import {
  Box,
  Collapse,
  CompactMarkdown,
  IntegrationIcon,
  Paragraph,
  Press,
  Spinner,
  Text,
} from "@card-kit";
import { useState } from "react";
import type { ToolCallEntry } from "../../chat";
import { ChevronDown } from "../brand-icons";
import { surfaceVariants } from "../surface";
import { WaitingForApprovalPill } from "./approval-marks";
import { OutputTruncatedNote } from "./OutputTruncatedNote";
import { StepRow } from "./StepRow";
import { STEP_ICON_PX } from "./step-icon";
import type { EnrichedSubagentGroup, StepCallbacks } from "./thread.types";

function deriveSubagentSteps(
  group: EnrichedSubagentGroup,
  pendingApprovalToolCallIds: ReadonlySet<string>,
) {
  // spawn_subagent is excluded here; it renders as nested SubagentRows.
  const visible = group.tool_calls.flatMap((tc, at) =>
    tc.tool_name === "spawn_subagent" ? [] : [{ tc, key: group.step_keys[at] }],
  );
  const visibleSteps = visible.map(({ tc }) => tc);
  return {
    visibleSteps,
    // The server keys steps by stream-stable structure, so a growing reasoning delta keeps its `expanded` state.
    stepKeys: visible.map(({ key }) => key),
    awaitingApproval: visibleSteps.some(
      (tc) =>
        !("reasoning" in tc) &&
        !!tc.tool_call_id &&
        pendingApprovalToolCallIds.has(tc.tool_call_id),
    ),
    // Thinking blocks aren't "tools".
    toolCount: visibleSteps.filter((s) => !("reasoning" in s)).length,
  };
}

function SubagentIcon({ group }: Readonly<{ group: EnrichedSubagentGroup }>) {
  return (
    <IntegrationIcon
      integrationId={group.tool_category ?? "subagent"}
      iconUrl={group.icon_url}
      size={STEP_ICON_PX}
      showBackground
    />
  );
}

function SubagentTextBlock({
  title,
  content,
  className,
  originalLength,
}: Readonly<{
  title: string;
  content: string;
  className: string;
  /** Set when the server cut content: how long the whole text was. */
  originalLength?: number;
}>) {
  return (
    <Box
      className={surfaceVariants({
        tone: "panel",
        size: "sm",
        className: `${className} text-2xs w-full sm:w-fit`,
      })}
    >
      <Text className="text-ink-faint font-medium mb-0.5 block">{title}</Text>
      <CompactMarkdown content={content} />
      {originalLength != null && (
        <OutputTruncatedNote originalLength={originalLength} />
      )}
    </Box>
  );
}

function SubagentStepList({
  steps,
  stepKeys,
  lastIsTerminal,
  callbacks,
}: Readonly<{
  steps: ToolCallEntry[];
  stepKeys: string[];
  /** False when nested subagents follow the last step, so its connector continues. */
  lastIsTerminal: boolean;
  callbacks: StepCallbacks;
}>) {
  if (steps.length === 0) return null;
  return (
    <Box className="space-y-0">
      {steps.map((tc, tIdx) => (
        <StepRow
          key={stepKeys[tIdx]}
          call={tc}
          isLast={tIdx === steps.length - 1 && lastIsTerminal}
          {...callbacks}
        />
      ))}
    </Box>
  );
}

interface SubagentBodyProps {
  group: EnrichedSubagentGroup;
  expanded: boolean;
  onToggle: () => void;
  steps: ReturnType<typeof deriveSubagentSteps>;
  isStreaming: boolean;
  callbacks: StepCallbacks;
}

function RunningSubagentBody({
  group,
  expanded,
  onToggle,
  steps,
  callbacks,
}: Readonly<SubagentBodyProps>) {
  return (
    <>
      <Press
        className="min-h-8 flex items-center gap-2 cursor-pointer w-full group/sa"
        onPress={onToggle}
      >
        <Text className="text-xs font-medium text-ink-muted group-hover/sa:text-ink-body transition-colors mr-auto">
          {group.subagent_name}
        </Text>
        {steps.awaitingApproval ? (
          <WaitingForApprovalPill />
        ) : (
          <Spinner size="sm" color="current" />
        )}
        <ChevronDown
          className={`text-ink-ghost transition-transform duration-200 ${expanded ? "rotate-180" : ""}`}
          width={14}
          height={14}
        />
      </Press>
      {expanded && (
        <Box className="mt-1">
          {/* The task is known at spawn time, so show it live rather than on completion. */}
          {group.handoff_input && (
            <SubagentTextBlock
              title="Task"
              content={group.handoff_input}
              className="mb-2"
            />
          )}
          <SubagentStepList
            steps={steps.visibleSteps}
            stepKeys={steps.stepKeys}
            lastIsTerminal
            callbacks={callbacks}
          />
        </Box>
      )}
    </>
  );
}

function CompletedSubagentHeader({
  group,
  expanded,
  onToggle,
  toolCount,
}: Readonly<{
  group: EnrichedSubagentGroup;
  expanded: boolean;
  onToggle: () => void;
  toolCount: number;
}>) {
  return (
    <Press
      className="min-h-8 flex flex-col justify-center w-full text-left group/sa cursor-pointer"
      onPress={onToggle}
    >
      <Box className="flex items-center">
        <Text className="text-xs font-medium text-ink group-hover/sa:text-ink-strong transition-colors mr-auto">
          {group.subagent_name}
        </Text>
        <Box className="flex items-center gap-1 ml-4 shrink-0">
          {group.duration_ms != null && (
            <Text className="text-3xs text-ink-ghost tabular-nums">
              {(group.duration_ms / 1000).toFixed(1)}s
            </Text>
          )}
          <ChevronDown
            className={`text-ink-ghost transition-transform duration-200 ${expanded ? "rotate-180" : ""}`}
            width={14}
            height={14}
          />
        </Box>
      </Box>
      <Paragraph className="text-2xs text-ink-ghost leading-tight">
        Subagent
        {toolCount > 0 && ` · ${toolCount} tool${toolCount === 1 ? "" : "s"}`}
      </Paragraph>
    </Press>
  );
}

function CompletedSubagentBody({
  group,
  expanded,
  onToggle,
  steps,
  isStreaming,
  callbacks,
}: Readonly<SubagentBodyProps>) {
  const { visibleSteps } = steps;
  const hasNested = group.nested_subagents.length > 0;
  return (
    <>
      <CompletedSubagentHeader
        group={group}
        expanded={expanded}
        onToggle={onToggle}
        toolCount={steps.toolCount}
      />

      <Collapse isOpen={expanded}>
        <Box className="mt-1.5 mb-1">
          {group.handoff_input && (
            <SubagentTextBlock
              title="Task"
              content={group.handoff_input}
              className="mb-2"
            />
          )}

          <SubagentStepList
            steps={visibleSteps}
            stepKeys={steps.stepKeys}
            lastIsTerminal={!hasNested}
            callbacks={callbacks}
          />

          {hasNested && (
            <Box className={visibleSteps.length > 0 ? "mt-1" : ""}>
              {group.nested_subagents.map((nested) => (
                <SubagentRow
                  key={`nested-${nested.subagent_id}`}
                  group={nested}
                  isLast
                  isStreaming={isStreaming}
                  {...callbacks}
                />
              ))}
            </Box>
          )}

          {group.handoff_output && (
            <SubagentTextBlock
              title="Result"
              content={group.handoff_output}
              className="mt-2"
              originalLength={group.handoff_output_original_length}
            />
          )}
        </Box>
      </Collapse>
    </>
  );
}

export function SubagentRow({
  group,
  isLast,
  isStreaming,
  ...callbacks
}: StepCallbacks & {
  group: EnrichedSubagentGroup;
  isLast: boolean;
  /** A subagent only counts as running while its stream is live, so a dropped `subagent_end` can't spin forever. */
  isStreaming: boolean;
}) {
  // completed_at is null both while running AND when the end event never arrived; the live stream tells them apart.
  const isRunning = group.completed_at === null && isStreaming;
  // Start expanded while running so live tool calls are visible by default.
  const [expanded, setExpanded] = useState(() => isRunning);
  const bodyProps: SubagentBodyProps = {
    group,
    expanded,
    onToggle: () => setExpanded((e) => !e),
    steps: deriveSubagentSteps(group, callbacks.pendingApprovalToolCallIds),
    isStreaming,
    callbacks,
  };

  return (
    <Box className="flex items-stretch gap-2 pb-2">
      <Box className="flex flex-col items-center self-stretch">
        <Box className="min-h-8 min-w-7 flex items-center justify-center shrink-0">
          <SubagentIcon group={group} />
        </Box>
        {!isLast && <Box className="w-px flex-1 bg-control min-h-2" />}
      </Box>
      <Box className="flex-1 min-w-0">
        {isRunning ? (
          <RunningSubagentBody {...bodyProps} />
        ) : (
          <CompletedSubagentBody {...bodyProps} />
        )}
      </Box>
    </Box>
  );
}
