import {
  Accordion,
  accordionVariants,
  Box,
  IntegrationIcon,
  PopIn,
  Text,
} from "@card-kit";
import { type ReactNode, useMemo, useState } from "react";
import type { ToolTimeline } from "../../api/generated";
import type { ToolCallEntry } from "../../chat";
import {
  APPROVAL_REQUEST_TOOL_NAME,
  type ApprovalRequestData,
} from "../../chat/approvals";
import { cardData } from "../../conversation/selectors";
import { ChevronDown } from "../brand-icons";
import { StepRow } from "./StepRow";
import { SubagentRow } from "./SubagentRow";
import { STEP_ICON_PX } from "./step-icon";
import type {
  ApprovalReceipt,
  EnrichedSubagentGroup,
  StepCallbacks,
} from "./thread.types";

const accordionStyles = accordionVariants({ density: "flush" });
const SHOW_ICONS = 10;

/** One row of the server's timeline, read as the shape its kind names. */
type TimelineItem =
  | { kind: "tool"; key: string; data: ToolCallEntry }
  | { kind: "subagent"; key: string; data: EnrichedSubagentGroup };

function StackedIcons({
  icons,
  dropIn,
}: Readonly<{
  icons: { category: string; iconUrl?: string }[];
  /** Each one pops in as it joins the row. */
  dropIn: boolean;
}>) {
  const display = icons.slice(0, SHOW_ICONS);
  if (display.length === 0) return null;

  return (
    <Box className="flex min-h-8 items-center -space-x-2">
      {display.map((d, i) => {
        const icon = (
          <IntegrationIcon
            integrationId={d.category}
            iconUrl={d.iconUrl}
            size={STEP_ICON_PX}
            showBackground
          />
        );
        const tilt = i % 2 === 0 ? "rotate-8" : "-rotate-8";
        return (
          <Box
            key={d.category}
            className={`pile-icon relative flex min-w-7 items-center justify-center ${display.length > 1 ? tilt : ""}`}
            style={{ zIndex: i }}
          >
            {dropIn ? <PopIn index={0}>{icon}</PopIn> : icon}
          </Box>
        );
      })}
      {icons.length > SHOW_ICONS && (
        <Box className="z-0 flex size-7 min-h-7 min-w-7 items-center justify-center rounded-lg bg-control text-xs text-ink-muted font-normal">
          {`+${icons.length - SHOW_ICONS}`}
        </Box>
      )}
    </Box>
  );
}

/** The turn's approvals by the call they are about, so each decision shows on its own row. */
function approvalsByCall(timeline: ToolTimeline): StepCallbacks {
  const pending = new Set<string>();
  const outcomes = new Map<string, ApprovalReceipt>();
  const asked = cardData(
    timeline,
    APPROVAL_REQUEST_TOOL_NAME,
  ) as (ApprovalRequestData | null)[];
  for (const data of asked) {
    if (!data?.tool_call_id) continue;
    if (data.status === "waiting") pending.add(data.tool_call_id);
    else
      outcomes.set(data.tool_call_id, {
        status: data.status,
        decider: data.decider ?? null,
        action: data.action ?? null,
        feedback: data.feedback ?? null,
      });
  }
  return {
    pendingApprovalToolCallIds: pending,
    approvalOutcomeByToolCallId: outcomes,
  };
}

interface ToolThreadProps {
  timeline: ToolTimeline;
  /** Whether the message is still streaming: a subagent whose end never arrived must not spin forever. */
  isStreaming: boolean;
  /**
   * For a screen that shows the call under way by itself, above which this row fills up: it counts
   * what is done while running, and keeps its icons from the first one on.
   */
  progress?: "running" | "finished";
  /** Held by its screen when set: then the icons are on the pile only while the list is closed. */
  expansion?: { isExpanded: boolean; onChange: (isExpanded: boolean) => void };
  /** Said in place of "Used N tools", for a screen where this row is all there is of the work. */
  label?: ReactNode;
}

function threadLabel(
  count: number,
  progress: ToolThreadProps["progress"],
): string {
  // A turn can be thinking-only (comms reasoning with no tool call), and
  // "Used 0 tools" is a nonsense label for it.
  if (count === 0) return "Thinking";
  if (progress === "running") return `${count} done`;
  const word = count === 1 ? "tool" : "tools";
  return `Used ${count} ${word}`;
}

/** What GAIA did for a message: "Used N tools", opening to every step in order. */
export function ToolThread({
  timeline,
  isStreaming,
  progress,
  expansion,
  label,
}: Readonly<ToolThreadProps>) {
  const steps = timeline.steps as readonly TimelineItem[];
  const approvals = useMemo(() => approvalsByCall(timeline), [timeline]);
  const [isOpened, setIsOpened] = useState(false);
  const isExpanded = expansion?.isExpanded ?? isOpened;
  const setIsExpanded = expansion?.onChange ?? setIsOpened;
  // Kept for good: a row that was filled live must not draw its icons again once it is done.
  const [filledLive] = useState(progress === "running");
  // Total tool count (root-level + all nested subagent tool calls)
  const totalToolCount = useMemo(() => {
    // Thinking steps (entries carrying `reasoning`) are not tools — exclude them
    // from the "Used N tools" count.
    const countSubagent = (sg: EnrichedSubagentGroup): number => {
      // spawn_subagent steps are hidden by SubagentRow (they render as nested
      // rows), so exclude them here too or the total overcounts what's shown.
      let n = sg.tool_calls.filter(
        (tc) => !("reasoning" in tc) && tc.tool_name !== "spawn_subagent",
      ).length;
      for (const nested of sg.nested_subagents) n += countSubagent(nested);
      return n;
    };
    let count = 0;
    for (const item of steps) {
      if (item.kind === "tool") {
        if (!("reasoning" in item.data)) count += 1;
      } else {
        count += countSubagent(item.data);
      }
    }
    return count;
  }, [steps]);

  // Stacked icons — deduplicated by category across all items. Data only; the
  // JSX subtree lives in <StackedIcons>, rendered after the early return.
  const uniqueIcons = useMemo(() => {
    const seenCategories = new Set<string>();
    const icons: { category: string; iconUrl?: string }[] = [];

    for (const item of steps) {
      const { data } = item;
      // Thinking steps have no tool icon — keep them out of the stacked icons.
      if ("reasoning" in data) continue;
      const cat =
        item.kind === "tool"
          ? data.tool_category || "general"
          : data.tool_category || "subagent";
      if (seenCategories.has(cat)) continue;
      seenCategories.add(cat);
      icons.push({
        category: cat,
        iconUrl: data.icon_url ?? undefined,
      });
    }

    return icons;
  }, [steps]);

  if (steps.length === 0) return null;
  const hasIcons =
    totalToolCount > (progress ? 0 : 1) && !(expansion && isExpanded);

  return (
    <Box className="w-full max-w-140 sm:w-fit">
      <Accordion
        expandedKeys={isExpanded ? ["tools"] : []}
        onExpandedChange={(keys) => {
          setIsExpanded(keys.has("tools"));
        }}
      >
        <Accordion.Item id="tools">
          <Accordion.Heading>
            <Accordion.Trigger
              className={accordionStyles.trigger({
                className: "cursor-pointer",
              })}
            >
              <Box className="flex min-h-8 items-center hover:text-ink-strong text-ink-faint">
                {hasIcons && (
                  <StackedIcons icons={uniqueIcons} dropIn={filledLive} />
                )}
                <Text
                  className={`text-xs font-medium transition-colors duration-200 ${hasIcons ? "ml-2" : ""}`}
                >
                  {label ?? threadLabel(totalToolCount, progress)}
                </Text>
                <ChevronDown
                  className={`${isExpanded ? "rotate-180" : ""} ml-2 shrink-0 transition-transform duration-200`}
                  width={18}
                  height={18}
                />
              </Box>
            </Accordion.Trigger>
          </Accordion.Heading>
          <Accordion.Panel>
            <Box className={accordionStyles.content()}>
              <Box className="pb-1">
                {steps.map((item, idx) => {
                  const isLast = idx === steps.length - 1;

                  if (item.kind === "tool") {
                    return (
                      <StepRow
                        key={item.key}
                        call={item.data}
                        isLast={isLast}
                        {...approvals}
                      />
                    );
                  }

                  return (
                    <SubagentRow
                      key={item.key}
                      group={item.data}
                      isLast={isLast}
                      isStreaming={isStreaming}
                      {...approvals}
                    />
                  );
                })}
              </Box>
            </Box>
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </Box>
  );
}
