"use client";

import type { HandoffDecisionResponse } from "@shared/api/generated";
import Image from "next/image";
import { useSearchParams } from "next/navigation";
import { LiveControl } from "@/features/browser/components/LiveControl";
import { useLiveBrowser } from "@/features/browser/hooks/useLiveBrowser";
import { HandoffDecision } from "@/features/chat/components/bubbles/bot/HandoffPrompt";
import { LiveScreen } from "@/features/chat/components/bubbles/bot/LiveScreen";

const settle = async (): Promise<HandoffDecisionResponse> => ({
  handoff_id: "dev",
  status: "completed",
});

/** The streamed frame stand-in: ?frame=<image url> (a real step screenshot), else a blank page. */
function Frame({ src }: { src: string | null }) {
  if (!src) return <div className="aspect-[8/5] w-full bg-zinc-200" />;
  return (
    <Image
      src={src}
      alt="Live browser frame"
      width={1280}
      height={800}
      unoptimized
      className="block h-auto w-full"
    />
  );
}

/** The real live screen, dialled straight at a browser host's live socket. */
function LiveCursorDemo({ url }: { url: string }) {
  const live = useLiveBrowser(url, false);
  return (
    <LiveControl
      control={{
        kind: "driving",
        title: "Pointing at the page",
        onStop: () => undefined,
      }}
    >
      <LiveScreen live={live} interactive={false} />
    </LiveControl>
  );
}

/** The live screen's control overlay in both states, for design review. */
export default function BrowserLiveDevPage() {
  const params = useSearchParams();
  const frame = params.get("frame");
  const liveUrl = params.get("live");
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
            <Frame src={frame} />
          </LiveControl>
        </div>
      </section>
      {liveUrl && (
        <section className="space-y-2">
          <h2 className="text-sm text-zinc-400">
            The cursor on a live browser host (?live=&lt;live_ws url&gt;)
          </h2>
          <div className="max-w-5xl overflow-hidden rounded-xl">
            <LiveCursorDemo url={liveUrl} />
          </div>
        </section>
      )}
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
            <Frame src={frame} />
          </LiveControl>
        </div>
      </section>
    </main>
  );
}
