"use client";

import { Spinner } from "@heroui/react";
import { AgentCursor } from "@/features/browser/components/AgentCursor";
import { PressRing } from "@/features/browser/components/PressRing";
import type { LiveBrowser } from "@/features/browser/hooks/useLiveBrowser";

interface LiveScreenProps {
  live: Pick<
    LiveBrowser,
    "canvasRef" | "keyboardRef" | "status" | "cursor" | "press"
  >;
  interactive: boolean;
}

/**
 * The live browser's screen: the canvas `useLiveBrowser` draws onto and, until
 * the stream is live, what it is waiting on. Every surface (chat card, side
 * panel, the bot user's live page) renders the screen through this.
 */
export function LiveScreen({ live, interactive }: Readonly<LiveScreenProps>) {
  return (
    <>
      {/* h-auto keeps the element at the frame's own aspect ratio (the canvas
          width/height attributes) — a forced CSS aspect stretches the image. */}
      <div className="relative">
        <canvas
          ref={live.canvasRef}
          width={1280}
          height={800}
          tabIndex={interactive ? 0 : -1}
          className={`block h-auto w-full outline-none ${
            interactive ? "cursor-crosshair touch-none" : "pointer-events-none"
          }`}
        />
        {interactive && live.status === "live" && (
          // A raw input on purpose: it is never seen, only focused, and HeroUI's Input
          // wraps it in visible chrome. 16px stops iOS zooming on focus.
          <input
            ref={live.keyboardRef}
            type="text"
            autoComplete="off"
            autoCapitalize="off"
            autoCorrect="off"
            spellCheck={false}
            tabIndex={-1}
            aria-label="Type into the live browser"
            className="pointer-events-none absolute top-0 left-0 size-px text-[16px] opacity-0"
          />
        )}
        <PressRing press={live.press} />
        {!interactive && <AgentCursor cursor={live.cursor} />}
      </div>
      {live.status !== "live" && (
        <div className="flex items-center gap-2 px-3 py-2 text-xs text-zinc-400">
          {live.status === "connecting" && (
            <Spinner size="sm" color="current" />
          )}
          {live.status === "closed"
            ? "This browser session has ended"
            : "Connecting…"}
        </div>
      )}
    </>
  );
}
