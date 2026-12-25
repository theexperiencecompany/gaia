import type { LiveSurface } from "@shared/cards/browser-task";
import type { BrowserTaskState } from "@shared/cards/useBrowserTask";
import {
  type BrowserHandoffSnapshot,
  HANDOFF_TAKE_OVER,
} from "@shared/conversation/browser-cards.types";
import { useCallback, useEffect, useRef } from "react";
import RightSidebarPanel from "@/components/layout/sidebar/RightSidebarPanel";
import { useLiveBrowser } from "@/features/browser/hooks/useLiveBrowser";
import { useLiveView } from "@/features/browser/hooks/useLiveView";
import { useBrowserPanel } from "@/features/browser/stores/browserPanelStore";
import { BrowserLivePanel } from "@/features/chat/components/browser/BrowserLivePanel";
import { LiveKeyboard } from "@/features/chat/components/bubbles/bot/LiveKeyboard";
import { LivePreview } from "@/features/chat/components/bubbles/bot/LivePreview";
import { LiveScreen } from "@/features/chat/components/bubbles/bot/LiveScreen";
import { useIsMobile } from "@/hooks/ui/useMobile";
import { useLayoutSidebar } from "@/stores/layoutStore";

export { browserApi } from "@/features/browser/api/browserApi";

/** The side-panel seam: which surface shows this card's live browser, opening
 * the panel on demand or on a handoff. A superseded card never holds the panel:
 * the later run on its browser does. */
function useBrowserSidePanel({
  cardId,
  pendingHandoff,
  superseded,
  laterCardId,
}: BrowserTaskState) {
  const isMobile = useIsMobile();
  const { setOpen: setLeftSidebarOpen } = useLayoutSidebar();
  const panelCardId = useBrowserPanel((state) => state.cardId);
  const openPanelStore = useBrowserPanel((state) => state.open);
  const closePanel = useBrowserPanel((state) => state.close);
  const inPanel = !!cardId && panelCardId === cardId && !superseded;

  // The panel follows the browser: a superseded card holding it passes it to the later run's card.
  useEffect(() => {
    if (
      superseded &&
      laterCardId &&
      laterCardId !== cardId &&
      panelCardId === cardId
    ) {
      openPanelStore(laterCardId);
    }
  }, [superseded, laterCardId, cardId, panelCardId, openPanelStore]);

  const openPanel = useCallback(() => {
    if (!cardId) return;
    openPanelStore(cardId);
    // The panel takes real estate from the chat column — collapse the app
    // sidebar so the conversation keeps a readable width beside the browser.
    setLeftSidebarOpen(false);
  }, [cardId, openPanelStore, setLeftSidebarOpen]);

  // A take-over is the moment the user must act in the live browser — surface the
  // panel once per handoff (desktop only; mobile keeps the in-card flow).
  const autoOpenedHandoffRef = useRef<string | null>(null);
  useEffect(() => {
    if (pendingHandoff?.mode !== HANDOFF_TAKE_OVER || isMobile) return;
    if (autoOpenedHandoffRef.current === pendingHandoff.handoff_id) return;
    autoOpenedHandoffRef.current = pendingHandoff.handoff_id;
    openPanel();
  }, [pendingHandoff, isMobile, openPanel]);

  let surface: LiveSurface = { kind: "card", openPanel };
  if (inPanel) surface = { kind: "panel" };
  else if (isMobile) surface = { kind: "mobile" };
  return { surface, closePanel };
}

/** Where a run's live browser shows: in the card while it works, or in the right-sidebar panel. */
export function useBrowserSurface(task: BrowserTaskState) {
  const { session, phase, pendingHandoff, superseded, currentTask } = task;
  const { surface, closePanel } = useBrowserSidePanel(task);
  // Only a live session has an owner: a token minted after it ends is refused, and a
  // superseded card leaves the browser to the run that holds it.
  const live = useLiveView(
    phase.ended || superseded ? null : session?.session_id,
  );
  return {
    surface,
    panel: surface.kind === "panel" && (
      <RightSidebarPanel mode="artifact" onClose={closePanel}>
        <BrowserLivePanel
          sessionId={session?.session_id ?? null}
          phase={phase}
          currentTask={currentTask ?? session?.task ?? null}
          pendingHandoff={pendingHandoff ?? null}
          onClose={closePanel}
        />
      </RightSidebarPanel>
    ),
    preview: phase.working && !superseded && live.socketUrl && live.pageUrl && (
      <LivePreview
        socketUrl={live.socketUrl}
        pageUrl={live.pageUrl}
        currentTask={currentTask}
        onDropped={live.renew}
        surface={surface}
      />
    ),
  };
}

/** The live page a hand-off is finished on: its screen in the card, and how to open it larger. */
export function useHandoffView(
  handoff: BrowserHandoffSnapshot,
  surface: LiveSurface,
) {
  const isInline = surface.kind !== "panel";
  const isMobile = useIsMobile();
  // A question opens no live view: the answer is typed in chat.
  const view = useLiveView(
    handoff.mode === HANDOFF_TAKE_OVER ? handoff.session_id : null,
  );
  // The side panel already streams this session: no second socket here.
  const live = useLiveBrowser(
    isInline ? view.socketUrl : null,
    true,
    view.renew,
  );
  return {
    screen: isInline && view.socketUrl && (
      <div className="mt-3 overflow-hidden rounded-xl bg-inset">
        <LiveScreen live={live} interactive />
        {isMobile && live.status === "live" && (
          <div className="px-3 py-2">
            <LiveKeyboard live={live} />
          </div>
        )}
      </div>
    ),
    pageUrl: view.pageUrl,
    // A web page cannot read what another site stored, so the sign-in happens in the live view.
    signIn: null,
  };
}
