"use client";

import type { HandoffDecisionResponse } from "@shared/api/generated";
import { LiveControl } from "@/features/browser/components/LiveControl";
import { HandoffDecision } from "@/features/chat/components/bubbles/bot/HandoffPrompt";

/** A page of this app stands in for the streamed frame: the overlay is what is under review. */
const FRAME_SRC = "/";

const settle = async (): Promise<HandoffDecisionResponse> => ({
  handoff_id: "dev",
  status: "completed",
});

function Frame() {
  return (
    <iframe
      src={FRAME_SRC}
      title="Live browser frame"
      className="pointer-events-none block aspect-[8/5] w-full bg-zinc-900"
    />
  );
}

/** The live screen's control overlay in both states, for design review. */
export default function BrowserLiveDevPage() {
  return (
    <main className="min-h-dvh space-y-8 bg-zinc-950 p-8 text-zinc-200">
      <section className="space-y-2">
        <h2 className="text-sm text-zinc-400">GAIA is driving</h2>
        <div className="max-w-5xl overflow-hidden rounded-xl">
          <LiveControl
            control={{
              kind: "driving",
              title: "Opened your AWS support case",
              onStop: () => undefined,
            }}
          >
            <Frame />
          </LiveControl>
        </div>
      </section>
      <section className="space-y-2">
        <h2 className="text-sm text-zinc-400">Your turn</h2>
        <div className="max-w-5xl overflow-hidden rounded-xl">
          <LiveControl
            control={{
              kind: "waiting",
              title: "Sign in to AWS so I can send your case reply",
              actions: <HandoffDecision post={settle} />,
            }}
          >
            <Frame />
          </LiveControl>
        </div>
      </section>
    </main>
  );
}
