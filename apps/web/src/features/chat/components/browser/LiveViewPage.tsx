"use client";

import { Spinner } from "@heroui/react";
import { Alert01Icon } from "@icons";
import { useHandoffDecision } from "@shared/cards/useHandoffDecision";
import type { ReactNode } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { GaiaWordmark } from "@/components/shared/GaiaWordmark";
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
import { LiveScreen } from "../bubbles/bot/LiveScreen";
import { LiveTools } from "../bubbles/bot/LiveTools";
import { LapsedLinkPanel } from "./LapsedLinkPanel";
import { LiveDecision } from "./LiveDecision";
import { LiveEnded, type LiveEnding, LiveNotice } from "./LiveNotice";

/** The header's word on the stream, once there is a page to talk about. */
const STREAM_LABEL: Partial<
  Record<LiveStatus, { label: string; dot: string }>
> = {
  connecting: { label: "Reconnecting…", dot: "bg-warning" },
  live: { label: "Live, you're in control", dot: "bg-success" },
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
  /** The chat app the link was sent in; null when it was sent in none. */
  chat: string | null;
}

/**
 * The live browser full screen, for a user with no web session: a bot link, or the web
 * card's "open". A bot link is only sent for a step GAIA handed over, so its page is the
 * user's turn, answered from the bar (I'm done / Stop task); a token link answers nothing.
 * It opens on a cover and, once the step is settled or the link spent, ends on one message;
 * a link that lapsed while its step still waits offers to ask GAIA for a new one.
 */
export function LiveViewPage({
  code,
  token,
  chat,
}: Readonly<LiveViewPageProps>) {
  const touch = useMediaQuery(TOUCH_SCREEN_QUERY);
  const live = useLiveBrowser(liveSocketUrl(code, token), true);
  const screenRef = useFitToScreen(live.fitTo);
  const { decide, decided, settled } = useHandoffDecision((decision) =>
    browserApi.postLiveDecision(code, decision),
  );
  const lost = live.status === "lost";
  // The link closes as the answer lands: until the answer is back, that is not news.
  // A token lapses without a word, and only the chat can give another.
  const gone =
    (live.status === "closed" || (lost && token !== null)) && !decided;
  const ending: LiveEnding | null = settled ?? (gone ? "gone" : null);

  const control: LiveControlState = token
    ? { kind: "none" }
    : {
        kind: "waiting",
        title: live.page.title || hostOf(live.page.url) || "Live browser",
        actions: <LiveDecision decide={decide} decided={decided} />,
      };
  let over: ReactNode = null;
  if (ending) over = <LiveEnded ending={ending} chat={chat} />;
  else if (live.status === "lapsed") over = <LapsedLinkPanel code={code} />;
  const covered = lost || !live.shown;
  const stream = over || covered || decided ? null : STREAM_LABEL[live.status];

  return (
    <div className="flex h-dvh flex-col overflow-hidden bg-sunken text-ink">
      <header className="flex shrink-0 items-center gap-3 px-4 py-3">
        <GaiaWordmark width={82} height={24} />
        {stream && (
          <div className="ml-auto flex items-center gap-2 whitespace-nowrap text-sm text-ink-muted">
            <span className={`size-2 rounded-full ${stream.dot}`} />
            {stream.label}
          </div>
        )}
      </header>
      <main className="relative min-h-0 flex-1 bg-inherit">
        {over ?? (
          <>
            <div inert={covered} className="h-full">
              {touch ? (
                <LiveControl
                  control={control}
                  docked
                  tools={live.status === "live" && <LiveTools live={live} />}
                >
                  <div
                    ref={screenRef}
                    className="h-full overflow-hidden bg-inset"
                  >
                    <LiveScreen live={live} interactive />
                  </div>
                </LiveControl>
              ) : (
                <div className="h-full px-3.5 pb-3.5">
                  <div
                    ref={screenRef}
                    className="h-full overflow-hidden rounded-xl bg-inset"
                  >
                    <LiveControl control={control}>
                      <LiveScreen live={live} interactive />
                    </LiveControl>
                  </div>
                </div>
              )}
            </div>
            {/* Plain CSS: the motion bundle can load after the page is live, and a fade waiting on it never ends. */}
            <div
              aria-hidden={!covered}
              className={`absolute inset-0 z-20 bg-inherit transition-all duration-300 ${
                covered ? "" : "invisible opacity-0"
              }`}
            >
              {lost ? (
                <LiveNotice
                  icon={<Alert01Icon className="size-8 text-ink-muted" />}
                  title="Connection lost"
                  body="Check your internet, then try again."
                  action={
                    <GaiaButton onPress={live.redial}>Try again</GaiaButton>
                  }
                />
              ) : (
                <LiveNotice
                  icon={<Spinner size="lg" color="current" />}
                  title="Opening the browser…"
                />
              )}
            </div>
          </>
        )}
      </main>
    </div>
  );
}
