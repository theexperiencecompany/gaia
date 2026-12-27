"use client";

import { Spinner } from "@heroui/react";
import { useEffect, useRef } from "react";

import { StoryLine } from "@/features/tasks/components/asks/StoryLine";
import { GaiaMark } from "@/features/tasks/components/GaiaMark";
import { LiveRun } from "@/features/tasks/components/page/LiveRun";
import { LOOKING_INTO_IT } from "@/features/tasks/constants";

/** What GAIA does right now about what you just said, step by step as in a chat, brought into sight. */
export function SetToWork({ chatId }: { chatId?: string }) {
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // Browsers answer this with a promise, which must not go back to React.
    void end.current?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, []);
  return (
    <StoryLine isLast mark={<GaiaMark size={32} />}>
      <div ref={end}>
        <LiveRun chatId={chatId}>
          <p className="flex items-center gap-2 py-1 text-ink-muted">
            GAIA {LOOKING_INTO_IT}
            <Spinner size="sm" />
          </p>
        </LiveRun>
      </div>
    </StoryLine>
  );
}
