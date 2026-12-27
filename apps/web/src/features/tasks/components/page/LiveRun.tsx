"use client";

import { StopIcon } from "@icons";
import type { ReactNode } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChatItemBoundary } from "@/features/chat/components/bubbles/bot/ChatItemBoundary";
import { LiveTools } from "@/features/chat/gaia/LiveTools";
import { WorkingLine } from "@/features/chat/gaia/WorkingLine";
import { useLiveRun } from "@/features/tasks/hooks/useLiveRun";

/** What GAIA does for a task right now, as its chat shows it: one line that opens to the steps so far, and Stop. */
export function LiveRun({
  chatId,
  says,
  children,
}: {
  chatId?: string;
  /** Stands in place of the chat's own words, where the page knows better what goes on. */
  says?: string;
  /** What is said while its chat has nothing to show. */
  children: ReactNode;
}) {
  const { now, work, isStopping, stop } = useLiveRun(chatId);
  const text = isStopping ? now : (says ?? now);
  if (!text) return children;
  const line = (
    <span aria-live="polite" className="block text-base leading-6 font-normal">
      <WorkingLine text={text} />
    </span>
  );
  return (
    <div className="flex items-start gap-3">
      <div className="min-w-0 flex-1">
        {work && work.timeline.steps.length > 0 ? (
          <ChatItemBoundary
            item="tool_thread"
            messageId={work.id}
            resetKey={work.timeline.steps}
          >
            <LiveTools
              timeline={work.timeline}
              isStreaming
              isWorking
              now={line}
            />
          </ChatItemBoundary>
        ) : (
          <div className="py-1">{line}</div>
        )}
      </div>
      <GaiaButton
        size="sm"
        variant="default-soft"
        isPending={isStopping}
        onPress={() => void stop()}
        className="text-sm"
      >
        <StopIcon className="size-4" />
        Stop
      </GaiaButton>
    </div>
  );
}
