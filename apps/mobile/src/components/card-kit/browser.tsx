import type {
  HandoffDecision,
  HandoffDecisionResponse,
  LiveViewTokenResponse,
  SiteLoginRequest,
} from "@gaia/shared/api/generated";
import type { LiveSurface } from "@gaia/shared/cards/browser-task";
import type { BrowserTaskState } from "@gaia/shared/cards/useBrowserTask";
import type { SettleHandoff } from "@gaia/shared/cards/useHandoffDecision";
import type { BrowserHandoffSnapshot } from "@gaia/shared/conversation/browser-cards.types";
import { useQuery } from "@tanstack/react-query";
import { useRouter } from "expo-router";
import { useState } from "react";
import { toast } from "sonner-native";
import { api } from "@/lib/api";
import { webUrl } from "@/lib/constants";
import { canSignInToSites, signInToSite } from "../../../modules/site-sign-in";
import { Button } from "./button";
import { Box, Text } from "./elements";
import { Picture } from "./media";
import { Press } from "./press";

/** A fresh token this long before the old one lapses. */
const TOKEN_RENEW_LEAD_SECONDS = 60;

export const browserApi = {
  finishSignIn: (handoffId: string, login: SiteLoginRequest) =>
    api.post<HandoffDecisionResponse>(
      `/browser/handoffs/${encodeURIComponent(handoffId)}/login`,
      login,
    ),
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
  steps,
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
    preview: !phase.ended && !superseded && (
      <LatestScreen
        steps={steps}
        isWorking={phase.working}
        onOpen={pageUrl ? open : undefined}
      />
    ),
  };
}

/** What GAIA's browser shows now: its newest photo, replaced at every step, opening the live view. */
function LatestScreen({
  steps,
  isWorking,
  onOpen,
}: Readonly<{
  steps: BrowserTaskState["steps"];
  isWorking: boolean;
  onOpen: (() => void) | undefined;
}>) {
  const latest = steps.filter((step) => step.screenshot).at(-1);
  if (!latest && !onOpen) return null;
  // On the user's turn it is also how to do the step there, when a site refuses the app's own sheet.
  const label = isWorking ? "Watch live" : "Use the live browser";
  return (
    <Box className="gap-2">
      {latest?.screenshot && (
        <Press
          onPress={onOpen}
          disabled={!onOpen}
          className="w-full overflow-hidden rounded-xl"
          aria-label={label}
        >
          <Picture
            src={latest.screenshot}
            alt={latest.goal}
            width={1280}
            height={800}
            className="h-auto w-full"
          />
        </Press>
      )}
      {onOpen && (
        <Button variant="default-soft" size="sm" onPress={onOpen}>
          <Text>{label}</Text>
        </Button>
      )}
    </Box>
  );
}

/** Taking over opens the card's own live browser, so the ask shows no screen of its own. */
export function useHandoffView(
  handoff: BrowserHandoffSnapshot,
  _surface: LiveSurface,
) {
  const url = handoff.sign_in_url;
  return {
    screen: null,
    pageUrl: null,
    signIn:
      canSignInToSites && url
        ? (settle: SettleHandoff) => (
            <SignInButton
              handoffId={handoff.handoff_id}
              url={url}
              sites={handoff.sign_in_sites ?? []}
              onSettled={settle}
            />
          )
        : null,
  };
}

/** Signs in to the real site on the phone, then hands GAIA's browser that login. */
function SignInButton({
  handoffId,
  url,
  sites,
  onSettled,
}: Readonly<{
  handoffId: string;
  url: string;
  sites: readonly string[];
  onSettled: SettleHandoff;
}>) {
  const [isOpen, setIsOpen] = useState(false);
  const signIn = async () => {
    setIsOpen(true);
    try {
      const login = await signInToSite(url, sites);
      // Closing the sheet hands nothing over, so the user can open it again.
      if (login)
        onSettled((await browserApi.finishSignIn(handoffId, login)).status);
    } catch (error) {
      toast.error("GAIA could not use this sign-in", {
        description: error instanceof Error ? error.message : undefined,
      });
    }
    setIsOpen(false);
  };
  return (
    <Button
      className="flex-1 font-semibold"
      isPending={isOpen}
      onPress={() => void signIn()}
    >
      <Text>Sign in</Text>
    </Button>
  );
}
