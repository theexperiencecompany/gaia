import type {
  HandoffDecision,
  HandoffDecisionResponse,
  LiveViewTokenResponse,
} from "@gaia/shared/api/generated";
import type { LiveSurface } from "@gaia/shared/cards/browser-task";
import type { BrowserTaskState } from "@gaia/shared/cards/useBrowserTask";
import type { BrowserHandoffSnapshot } from "@gaia/shared/conversation/browser-cards.types";
import { useQuery } from "@tanstack/react-query";
import { useRouter } from "expo-router";
import { api } from "@/lib/api";
import { webUrl } from "@/lib/constants";
import { Button } from "./button";
import { Text } from "./elements";

/** A fresh token this long before the old one lapses. */
const TOKEN_RENEW_LEAD_SECONDS = 60;

export const browserApi = {
  postHandoffDecision: (handoffId: string, decision: HandoffDecision) =>
    api.post<HandoffDecisionResponse>(
      `/browser/handoffs/${encodeURIComponent(handoffId)}/decision`,
      { decision },
    ),
};

/** The live page of a session, carrying the token that opens it; null when there is none to watch. */
function useLivePageUrl(sessionId: string | null | undefined): string | null {
  const { data } = useQuery({
    queryKey: ["browser-live-view-token", sessionId],
    queryFn: () =>
      api.get<LiveViewTokenResponse>(
        `/browser/sessions/${encodeURIComponent(sessionId ?? "")}/live-view-token`,
      ),
    enabled: !!sessionId,
    staleTime: Number.POSITIVE_INFINITY,
    gcTime: 0,
    // A refusal means the session is gone; asking again cannot change that.
    retry: false,
    refetchInterval: ({ state }) =>
      state.status === "success" && state.data
        ? Math.max(state.data.expires_in - TOKEN_RENEW_LEAD_SECONDS, 0) * 1000
        : false,
  });
  if (!sessionId || !data) return null;
  return webUrl(
    `/live/${encodeURIComponent(sessionId)}?t=${encodeURIComponent(data.token)}`,
  );
}

/** A phone has no side panel: the live browser fills the screen, inside the app. */
export function useBrowserSurface({
  session,
  phase,
  superseded,
}: BrowserTaskState) {
  const router = useRouter();
  const pageUrl = useLivePageUrl(
    phase.ended || superseded ? null : session?.session_id,
  );
  const open = () => {
    if (pageUrl)
      router.push({
        pathname: "/file",
        params: { url: pageUrl, name: "Live browser" },
      });
  };
  const surface: LiveSurface = { kind: "card", openPanel: open };
  return {
    surface,
    panel: null,
    preview: phase.working && pageUrl && (
      <Button variant="default-soft" size="sm" onPress={open}>
        <Text>Watch live</Text>
      </Button>
    ),
  };
}

/** Taking over opens the card's own live browser, so the ask shows no screen of its own. */
export function useHandoffView(
  _handoff: BrowserHandoffSnapshot,
  _surface: LiveSurface,
) {
  return { screen: null, pageUrl: null };
}
