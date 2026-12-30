"use client";

import { Spinner } from "@heroui/react";
import { memo } from "react";
import { AgentCursor } from "@/features/browser/components/AgentCursor";
import { PageControls } from "@/features/browser/components/PageControls";
import { PressRing } from "@/features/browser/components/PressRing";
import type { LiveBrowser } from "@/features/browser/hooks/useLiveBrowser";
import { clientLazy } from "@/lib/clientLazy";

const PageQuestionDialog = clientLazy(() =>
  import("@/features/browser/components/PageQuestionDialog").then((module) => ({
    default: module.PageQuestionDialog,
  })),
);

interface LiveScreenProps {
  live: Pick<
    LiveBrowser,
    | "canvasRef"
    | "typingRef"
    | "keyboardRef"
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
 * The live browser's screen: the canvas `useLiveBrowser` draws onto and, until
 * the stream is live, what it is waiting on. Every surface (chat card, side
 * panel, the bot user's live page) renders the screen through this.
 */
export function LiveScreen({ live, interactive }: Readonly<LiveScreenProps>) {
  const { canvasRef, typingRef } = live;
  return (
    <>
      {/* h-auto keeps the element at the frame's own aspect ratio (the canvas
          width/height attributes) — a forced CSS aspect stretches the image. Never
          wider than the page either: a small sign-in popup is shown at its size. */}
      <div className="relative mx-auto w-fit max-w-full">
        <canvas
          ref={canvasRef}
          width={1280}
          height={800}
          className={`block h-auto max-w-full ${
            interactive ? "cursor-crosshair touch-none" : "pointer-events-none"
          }`}
        />
        {/* Editable, so the user's own browser knows typing goes here: an extension keeps its
            single-key shortcuts (r to reload) off it, and an input method composes in it, unseen.
            A phone's keyboard opens for KeyboardInput alone. */}
        <div
          ref={typingRef}
          contentEditable={interactive}
          inputMode="none"
          spellCheck={false}
          tabIndex={interactive ? 0 : -1}
          className="pointer-events-none absolute inset-0 overflow-hidden text-transparent caret-transparent outline-none"
        />
        {interactive && live.status === "live" && (
          <>
            <KeyboardInput inputRef={live.keyboardRef} />
            <PageControls controls={live.controls} pick={live.pick} />
          </>
        )}
        <PressRing press={live.press} />
        {!interactive && <AgentCursor cursor={live.cursor} />}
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

/**
 * The input a phone's keyboard types into: never seen, only focused, so it is raw, without
 * HeroUI's visible chrome. useLiveKeyboard owns its type and place, and React puts an
 * input's type back on every render, so this one renders once.
 */
const KeyboardInput = memo(function KeyboardInput({
  inputRef,
}: Readonly<{ inputRef: LiveBrowser["keyboardRef"] }>) {
  return (
    <input
      ref={inputRef}
      type="text"
      autoComplete="off"
      autoCapitalize="off"
      autoCorrect="off"
      spellCheck={false}
      tabIndex={-1}
      aria-label="Type into the live browser"
      // 16px stops iOS zooming on focus.
      className="pointer-events-none absolute top-0 left-0 size-px text-base opacity-0"
    />
  );
});
