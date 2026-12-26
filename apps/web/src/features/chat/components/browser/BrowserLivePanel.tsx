"use client";

import { Tooltip } from "@heroui/react";
import {
  AiWebBrowsingIcon,
  Cancel01Icon,
  SquareArrowUpRight02Icon,
  SquareLock02Icon,
} from "@icons";
import { BrowserStatusChip } from "@shared/cards/BrowserStatusChip";
import type { BrowserCardPhase } from "@shared/cards/browser-task";
import { faviconUrl } from "@shared/cards/favicon";
import { HandoffDecision } from "@shared/cards/HandoffPrompt";
import { HANDOFF_TAKE_OVER } from "@shared/conversation/browser-cards.types";
import Image from "next/image";
import { useEffect, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { browserApi } from "@/features/browser/api/browserApi";
import {
  LiveControl,
  type LiveControlState,
} from "@/features/browser/components/LiveControl";
import { LIVE_PAGE_SIZE } from "@/features/browser/constants";
import { useLiveBrowser } from "@/features/browser/hooks/useLiveBrowser";
import { useLiveView } from "@/features/browser/hooks/useLiveView";
import { useStopStream } from "@/features/chat/hooks/useStopStream";
import type {
  BrowserHandoffDecision,
  BrowserHandoffSnapshot,
} from "@/types/features/browserTaskTypes";
import { LiveScreen } from "../bubbles/bot/LiveScreen";

// The tab's surface color — the cove curves and the toolbar must all be
// exactly this so tab → toolbar reads as one continuous piece of chrome.
const TAB_SURFACE = "var(--color-card)";

// Long enough to read the final status, short enough not to feel stuck open.
const PANEL_CLOSE_DELAY_MS = 2500;

function hostnameOf(url: string | null): string | null {
  if (!url) return null;
  try {
    return new URL(url).hostname || null;
  } catch {
    return null;
  }
}

/** Strip the scheme + trailing slash the way Chrome's omnibox displays URLs. */
function displayUrl(url: string | null): string {
  if (!url) return "about:blank";
  return url.replace(/^https?:\/\//, "").replace(/\/$/, "");
}

/**
 * The smooth "lip" where the tab meets the toolbar: an inverted-radius curve
 * on each side, drawn as a small SVG in the tab's own color.
 */
function TabCove({ side }: Readonly<{ side: "left" | "right" }>) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 16 16"
      className={`absolute bottom-0 size-4 ${
        side === "left" ? "-left-4" : "-right-4 -scale-x-100"
      }`}
    >
      <path d="M16 0 Q16 16 0 16 L16 16 Z" fill={TAB_SURFACE} />
    </svg>
  );
}

interface BrowserLivePanelProps {
  /** The session the run is on now: it changes when the run falls back to another engine. */
  sessionId: string | null;
  phase: BrowserCardPhase;
  currentTask: string | null;
  pendingHandoff: BrowserHandoffSnapshot | null;
  onClose: () => void;
}

/**
 * The live browser as a browser: a Chrome-style surface in the right side
 * panel — a tab carrying the page's favicon and title, an omnibox, and the
 * live screen with who is in control laid over it (LiveControl). The chat's
 * browser card that owns the panel renders it from its own SSE-driven state.
 */
export function BrowserLivePanel({
  sessionId,
  phase,
  currentTask,
  pendingHandoff,
  onClose,
}: Readonly<BrowserLivePanelProps>) {
  // A finished run has nothing left to watch (the socket is gone, the card has
  // the recap), so hand the width back to the conversation — after a beat, so
  // the final frame and status are seen rather than vanishing on completion.
  const { ended } = phase;
  useEffect(() => {
    if (!ended) return undefined;
    const timer = setTimeout(onClose, PANEL_CLOSE_DELAY_MS);
    return () => clearTimeout(timer);
  }, [ended, onClose]);

  const interactive = pendingHandoff?.mode === HANDOFF_TAKE_OVER;
  const { socketUrl, pageUrl, renew } = useLiveView(ended ? null : sessionId);
  const live = useLiveBrowser(socketUrl, interactive, renew);
  // At its own size, as sharp as this screen: the panel is too narrow to lay a desktop page out to.
  const { fitTo } = live;
  useEffect(() => {
    if (interactive) fitTo(LIVE_PAGE_SIZE.width, LIVE_PAGE_SIZE.height);
  }, [interactive, fitTo]);
  const stop = useStopStream();
  const control = panelControl(phase, currentTask, pendingHandoff, stop);

  return (
    <div className="flex h-full min-h-0 flex-col overflow-y-auto bg-inset">
      <TabStrip
        title={live.page.title}
        host={hostnameOf(live.page.url)}
        favicon={live.page.favicon}
        phase={phase}
        onClose={onClose}
      />
      <Omnibox url={live.page.url} pageUrl={pageUrl} />
      <LiveControl control={control}>
        {socketUrl ? (
          <LiveScreen live={live} interactive={interactive} />
        ) : (
          <div className="flex aspect-[8/5] items-center justify-center bg-raised text-sm text-ink-faint">
            {ended ? "This browser session has ended." : "Connecting…"}
          </div>
        )}
      </LiveControl>
    </div>
  );
}

function TabStrip({
  title,
  host,
  favicon,
  phase,
  onClose,
}: Readonly<{
  title: string | null;
  host: string | null;
  favicon: string | null;
  phase: BrowserCardPhase;
  onClose: () => void;
}>) {
  const [faviconFailed, setFaviconFailed] = useState(false);
  // The icon the PAGE declares (what the user's own browser tab shows).
  // The icon service is only the fallback for a page that declares none.
  const iconSrc = favicon || (host ? faviconUrl(host, 64) : null);
  return (
    <div className="flex items-end px-4 pt-2">
      <div className="relative flex h-9 min-w-0 max-w-[60%] items-center gap-2 rounded-t-xl bg-card px-4">
        <TabCove side="left" />
        {iconSrc && !faviconFailed ? (
          <Image
            src={iconSrc}
            alt=""
            width={14}
            height={14}
            unoptimized
            className="size-3.5 shrink-0 rounded-sm"
            onError={() => setFaviconFailed(true)}
          />
        ) : (
          <AiWebBrowsingIcon className="size-3.5 shrink-0 text-ink-muted" />
        )}
        <span className="truncate text-xs text-ink">{title || "New tab"}</span>
        <TabCove side="right" />
      </div>
      <div className="ml-auto flex items-center gap-1.5 pb-1.5 pl-4">
        <BrowserStatusChip phase={phase} />
        <GaiaButton
          shape="pill"
          isIconOnly
          size="sm"
          variant="ghost"
          tone="muted"
          aria-label="Close browser panel"
          onPress={onClose}
        >
          <Cancel01Icon className="size-4" />
        </GaiaButton>
      </div>
    </div>
  );
}

/** The omnibox — one continuous surface with the tab. No back or reload glyphs:
 * this browser is driven by the agent, and a control that cannot act is worse
 * than no control. */
function Omnibox({
  url,
  pageUrl,
}: Readonly<{
  url: string | null;
  pageUrl: string | null;
}>) {
  return (
    <div className="flex items-center gap-2 bg-card px-4 py-2">
      <div className="flex min-w-0 flex-1 items-center gap-2 rounded-full bg-inset px-3.5 py-1.5">
        {url?.startsWith("https://") && (
          <SquareLock02Icon className="size-3 shrink-0 text-ink-faint" />
        )}
        <span className="truncate text-xs text-ink-muted">
          {displayUrl(url)}
        </span>
      </div>
      {pageUrl && (
        <Tooltip delay={400}>
          <LinkButton
            shape="pill"
            href={pageUrl}
            target="_blank"
            rel="noopener noreferrer"
            variant="ghost"
            size="sm"
            isIconOnly
            tone="muted"
            className="shrink-0"
            aria-label="Open the live browser in a new tab"
          >
            <SquareArrowUpRight02Icon className="size-4" />
          </LinkButton>
          <Tooltip.Content>Open in a new tab</Tooltip.Content>
        </Tooltip>
      )}
    </div>
  );
}

/** Who holds the panel's browser: the user while a handoff waits on them, GAIA while the run works. */
function panelControl(
  phase: BrowserCardPhase,
  currentTask: string | null,
  pendingHandoff: BrowserHandoffSnapshot | null,
  stop: () => void,
): LiveControlState {
  if (pendingHandoff) {
    const post = (decision: BrowserHandoffDecision) =>
      browserApi.postHandoffDecision(pendingHandoff.handoff_id, decision);
    return {
      kind: "waiting",
      title: pendingHandoff.reason,
      actions: (
        <HandoffDecision
          key={pendingHandoff.handoff_id}
          post={post}
          resumable={pendingHandoff.mode === HANDOFF_TAKE_OVER}
        />
      ),
    };
  }
  if (phase.working && currentTask) {
    return { kind: "driving", title: currentTask, onStop: stop };
  }
  return { kind: "none" };
}
