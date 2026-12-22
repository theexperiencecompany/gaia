import type {
  HandoffDecision,
  HandoffDecisionResponse,
  LiveViewTokenResponse,
  SiteLoginRequest,
} from "@gaia/shared/api/generated";
import type { LiveSurface } from "@gaia/shared/cards/browser-task";
import type { BrowserTaskState } from "@gaia/shared/cards/useBrowserTask";
import {
  type BrowserHandoffSnapshot,
  HANDOFF_TAKE_OVER,
} from "@gaia/shared/conversation/browser-cards.types";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Platform } from "react-native";
import { toast } from "sonner-native";
import { api } from "@/lib/api";
import { webUrl } from "@/lib/constants";
import { signInToSite } from "../../../modules/site-sign-in";
import { Button, LinkButton } from "./button";
import { Text } from "./elements";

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

/** A phone has no side panel: the live browser opens as its own page. */
export function useBrowserSurface({
  session,
  phase,
  superseded,
}: BrowserTaskState) {
  const surface: LiveSurface = { kind: "mobile" };
  const pageUrl = useLivePageUrl(
    phase.ended || superseded ? null : session?.session_id,
  );
  return {
    surface,
    panel: null,
    preview: phase.working && pageUrl && (
      <LinkButton href={pageUrl} variant="default-soft" size="sm">
        <Text>Watch live</Text>
      </LinkButton>
    ),
  };
}

export function useHandoffView(
  handoff: BrowserHandoffSnapshot,
  _surface: LiveSurface,
) {
  // A question opens no live view: the answer is typed in chat.
  const pageUrl = useLivePageUrl(
    handoff.mode === HANDOFF_TAKE_OVER ? handoff.session_id : null,
  );
  const canSignInHere = Platform.OS === "ios" && !!handoff.sign_in_url;
  return {
    screen: canSignInHere && pageUrl && (
      <LinkButton href={pageUrl} variant="text" size="sm" tone="faint">
        <Text>Use the live view instead</Text>
      </LinkButton>
    ),
    pageUrl,
    signIn: canSignInHere && handoff.sign_in_url && (
      <SignInButton handoffId={handoff.handoff_id} url={handoff.sign_in_url} />
    ),
  };
}

/** Signs in to the real site on the phone, then hands GAIA's browser that login. */
function SignInButton({ handoffId, url }: { handoffId: string; url: string }) {
  const {
    mutate,
    isPending,
    data: isSignedIn,
  } = useMutation({
    mutationFn: async () => {
      const login = await signInToSite(url);
      if (!login) return false;
      await browserApi.finishSignIn(handoffId, login);
      return true;
    },
    onError: (error) =>
      toast.error("GAIA could not use this sign-in", {
        description: error.message,
      }),
  });
  return (
    <Button
      className="flex-1 font-semibold"
      isPending={isPending}
      // Closing the sheet hands nothing over, so the user can open it again.
      isDisabled={isSignedIn}
      onPress={() => mutate()}
    >
      <Text>Sign in</Text>
    </Button>
  );
}
