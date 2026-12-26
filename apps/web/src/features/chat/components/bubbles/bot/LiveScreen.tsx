"use client";

import { Spinner } from "@heroui/react";
import dynamic from "next/dynamic";
import { createPortal } from "react-dom";
import { AgentCursor } from "@/features/browser/components/AgentCursor";
import { PageControls } from "@/features/browser/components/PageControls";
import { PageLoading } from "@/features/browser/components/PageLoading";
import { PressRing } from "@/features/browser/components/PressRing";
import type { LiveBrowser } from "@/features/browser/hooks/useLiveBrowser";

const PageQuestionDialog = dynamic(() =>
  import("@/features/browser/components/PageQuestionDialog").then(
    (module) => module.PageQuestionDialog,
  ),
);

interface LiveScreenProps {
  live: Pick<
    LiveBrowser,
    | "stageRef"
    | "controlsLayer"
    | "loading"
    | "status"
    | "cursor"
    | "press"
    | "question"
    | "answer"
    | "controls"
    | "pick"
  >;
  interactive: boolean;
}

const WAITING_ON = {
  connecting: "Connecting…",
  lost: "Connection lost",
  lapsed: "This link expired",
  closed: "This browser session has ended",
} as const;

/**
 * The live browser's screen: the page `useLiveBrowser` shows and, until the
 * stream is live, what it is waiting on. Every surface (chat card, side
 * panel, the bot user's live page) renders the screen through this.
 */
export function LiveScreen({ live, interactive }: Readonly<LiveScreenProps>) {
  return (
    <>
      {/* The page goes in this place at its own shape, never wider than what is around it.
          Until its first picture the place has GAIA's page's shape. */}
      <div>
        <div
          ref={live.stageRef}
          className="relative mx-auto aspect-[8/5] overflow-hidden"
        >
          {interactive &&
            live.status === "live" &&
            live.controlsLayer &&
            createPortal(
              <PageControls controls={live.controls} pick={live.pick} />,
              live.controlsLayer,
            )}
          <PageLoading on={interactive && live.loading} />
          <PressRing press={live.press} />
          {!interactive && <AgentCursor cursor={live.cursor} />}
        </div>
      </div>
      {interactive && live.question && (
        <PageQuestionDialog
          key={live.question.number}
          question={live.question}
          answer={live.answer}
        />
      )}
      {live.status !== "live" && (
        <div className="flex items-center gap-2 px-3 py-2 text-xs text-ink-muted">
          {live.status === "connecting" && (
            <Spinner size="sm" color="current" />
          )}
          {WAITING_ON[live.status]}
        </div>
      )}
    </>
  );
}
