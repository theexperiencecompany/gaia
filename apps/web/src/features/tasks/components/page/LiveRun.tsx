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
  children,
}: {
  chatId?: string;
  /** What is said while its chat has nothing to show. */
  children: ReactNode;
}) {
  const { now, work, isStopping, stop } = useLiveRun(chatId);
  if (!now) return children;
  const line = (
    <span className="block text-base leading-6 font-normal">
      <WorkingLine text={now} />
    </span>
  );
  return (
    <div className="flex items-start gap-3">
      <div aria-live="polite" className="min-w-0 flex-1">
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
