"use client";

import { HandoffDecision } from "@shared/cards/HandoffPrompt";
import Image from "next/image";
import { useState } from "react";
import { browserApi, liveSocketUrl } from "@/features/browser/api/browserApi";
import {
  LiveControl,
  type LiveControlState,
} from "@/features/browser/components/LiveControl";
import { TOUCH_SCREEN_QUERY } from "@/features/browser/constants";
import { useFitToScreen } from "@/features/browser/hooks/useFitToScreen";
import {
  type LiveStatus,
  useLiveBrowser,
} from "@/features/browser/hooks/useLiveBrowser";
import useMediaQuery from "@/hooks/ui/useMediaQuery";
import type { BrowserHandoffDecision } from "@/types/features/browserTaskTypes";
import { LiveKeyboard } from "../bubbles/bot/LiveKeyboard";
import { LiveScreen } from "../bubbles/bot/LiveScreen";

const STATUS_LABEL: Record<LiveStatus, { label: string; dot: string }> = {
  connecting: { label: "Connecting…", dot: "bg-amber-500" },
  live: { label: "Live, you're in control", dot: "bg-emerald-500" },
  closed: { label: "Session ended", dot: "bg-red-500" },
};

function hostOf(url: string | null): string | null {
  if (!url) return null;
  try {
    return new URL(url).hostname || null;
  } catch {
    return null;
  }
}

interface LiveViewPageProps {
  /** The bot link's capability code, or a session id `token` authorizes. */
  code: string;
  /** A takeover token: the web card's "open" link. Absent on a bot link. */
  token: string | null;
}

/**
 * The live browser full screen, for a user with no web session: a bot user
 * opening their handoff link, or the web card opened in a new tab. Same
 * screen, input and decision as the chat card. A bot link is only ever sent
 * for a step GAIA handed over, so its page is the user's turn, answered from
 * the bar with the screen (I'm done / Stop task); a token link answers nothing.
 * On a phone or tablet the page takes the size of the screen above that bar.
 */
export function LiveViewPage({ code, token }: Readonly<LiveViewPageProps>) {
  const touch = useMediaQuery(TOUCH_SCREEN_QUERY);
  const live = useLiveBrowser(liveSocketUrl(code, token), true);
  const screenRef = useFitToScreen(live.fitTo, touch);
  const status = STATUS_LABEL[live.status];
  const [answered, setAnswered] = useState(false);
  const closed = live.status === "closed";
  const post = (decision: BrowserHandoffDecision) => {
    setAnswered(true);
    return browserApi.postLiveDecision(code, decision);
  };
  // A closed stream withdraws an undecided ask; the answer to one the user gave stays on screen.
  const control: LiveControlState =
    token || (closed && !answered)
      ? { kind: "none" }
      : {
          kind: "waiting",
          title: live.page.title || hostOf(live.page.url) || "Live browser",
          actions: <HandoffDecision post={post} closed={closed} />,
        };

  return (
    <div className="flex h-dvh flex-col overflow-hidden bg-zinc-950 text-zinc-200">
      <header className="flex shrink-0 items-center gap-3 px-4 py-3">
        <Image
          src="/brand/gaia_wordmark_white.png"
          alt="GAIA"
          width={82}
          height={24}
          priority
          className="mr-auto h-6 w-auto"
        />
        <div className="flex items-center gap-2 whitespace-nowrap text-[13px] text-zinc-400">
          <span className={`size-2 rounded-full ${status.dot}`} />
          {status.label}
        </div>
      </header>
      {touch ? (
        <main className="min-h-0 flex-1">
          <LiveControl
            control={control}
            docked
            tools={live.status === "live" && <LiveKeyboard live={live} />}
          >
            <div ref={screenRef} className="h-full overflow-y-auto bg-zinc-900">
              <LiveScreen live={live} interactive />
            </div>
          </LiveControl>
        </main>
      ) : (
        <main className="flex min-h-0 flex-1 items-start justify-center overflow-y-auto px-3.5 pb-3.5">
          <div className="w-full max-w-6xl overflow-hidden rounded-xl bg-zinc-900">
            <LiveControl control={control}>
              <LiveScreen live={live} interactive />
            </LiveControl>
          </div>
        </main>
      )}
    </div>
  );
}
