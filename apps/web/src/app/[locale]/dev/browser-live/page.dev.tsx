"use client";

import type { HandoffDecisionResponse } from "@shared/api/generated";
import { HandoffDecision } from "@shared/cards/HandoffPrompt";
import Image from "next/image";
import { useSearchParams } from "next/navigation";
import { LiveControl } from "@/features/browser/components/LiveControl";
import { useFitToScreen } from "@/features/browser/hooks/useFitToScreen";
import { useLiveBrowser } from "@/features/browser/hooks/useLiveBrowser";
import { LiveScreen } from "@/features/chat/components/bubbles/bot/LiveScreen";

const settle = async (): Promise<HandoffDecisionResponse> => ({
  handoff_id: "dev",
  status: "completed",
});

/** The streamed frame stand-in: ?frame=<image url> (a real step screenshot), else a blank page. */
function Frame({ src }: Readonly<{ src: string | null }>) {
  if (!src) return <div className="aspect-[8/5] w-full bg-card" />;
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
function LiveCursorDemo({ url }: Readonly<{ url: string }>) {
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

/** The page as the user drives it, filling the window. */
function LiveInUse({ url }: Readonly<{ url: string }>) {
  const live = useLiveBrowser(url, true);
  const screenRef = useFitToScreen(live.fitTo);
  return (
    <div ref={screenRef} className="h-dvh overflow-hidden bg-inset">
      <LiveControl
        control={{
          kind: "waiting",
          title: live.page.title ?? "Your turn",
          actions: <HandoffDecision post={settle} />,
        }}
      >
        <LiveScreen live={live} interactive />
      </LiveControl>
    </div>
  );
}

/** The live screen's control overlay in both states, for design review; ?mine=<live_ws url> drives one. */
export default function BrowserLiveDevPage() {
  const params = useSearchParams();
  const inUse = params.get("mine");
  if (inUse) return <LiveInUse url={inUse} />;
  const frame = params.get("frame");
  const liveUrl = params.get("live");
  return (
    <div className="min-h-dvh space-y-8 bg-sunken p-8 text-ink">
      <section className="space-y-2">
        <h2 className="text-sm text-ink-muted">GAIA is driving</h2>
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
          <h2 className="text-sm text-ink-muted">
            The cursor on a live browser host (?live=&lt;live_ws url&gt;)
          </h2>
          <div className="max-w-5xl overflow-hidden rounded-xl">
            <LiveCursorDemo url={liveUrl} />
          </div>
        </section>
      )}
      <section className="space-y-2">
        <h2 className="text-sm text-ink-muted">Your turn</h2>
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
    </div>
  );
}
