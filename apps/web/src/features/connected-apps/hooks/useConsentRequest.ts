import { ApiError } from "@shared/api";
import { useIsRestoring, useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useAuth } from "@/features/auth/hooks/useAuth";
import { useIsSignedOut } from "@/features/auth/hooks/useCurrentUser";
import { useIsPaid } from "@/features/pricing/hooks/useIsPaid";
import { connectedAppsApi } from "../api/connectedAppsApi";
import type { ConsentDecision } from "../types";
import { safeRedirect, UnsafeRedirectError } from "../utils";

const HTTP_GONE = 410;

const isGone = (error: Error | null): boolean =>
  error instanceof ApiError && error.status === HTTP_GONE;

export function useConsentRequest(requestId: string | null) {
  const { isAuthenticated } = useAuth();
  const isSignedOut = useIsSignedOut();
  const hasHydrated = !useIsRestoring();
  const { isPaid } = useIsPaid();
  const [allowWriteChoice, setAllowWrite] = useState<boolean | null>(null);

  const query = useQuery({
    queryKey: ["connected-apps", "consent", requestId],
    queryFn: () => connectedAppsApi.getConsentPrompt(requestId ?? ""),
    enabled: Boolean(requestId) && isAuthenticated,
    retry: false,
  });

  // An upgrade made from this page changes the server's answer; ask it again.
  const needsUpgrade = query.data?.requires_upgrade;
  const { refetch } = query;
  useEffect(() => {
    if (isPaid && needsUpgrade) void refetch();
  }, [isPaid, needsUpgrade, refetch]);

  const canOfferWrite = query.data?.offered === "read_write";
  // Starts at what the app asked for; the person can narrow it.
  const allowWrite = canOfferWrite && (allowWriteChoice ?? true);

  const decide = useMutation({
    mutationFn: async (decision: ConsentDecision) => {
      const { redirect_url } =
        decision === "approve"
          ? await connectedAppsApi.approve(
              requestId ?? "",
              allowWrite ? "read_write" : "read",
            )
          : await connectedAppsApi.decline(requestId ?? "");
      return safeRedirect(redirect_url);
    },
    // A full navigation: the redirect URL belongs to the app, not to this site.
    onSuccess: (redirectUrl) => window.location.assign(redirectUrl),
  });

  return {
    hasHydrated,
    isSignedOut,
    prompt: query.data,
    isLoading: query.isLoading,
    isExpired: !requestId || isGone(query.error) || isGone(decide.error),
    loadFailed: query.isError,
    isUnsafeRedirect: decide.error instanceof UnsafeRedirectError,
    retry: query.refetch,
    canOfferWrite,
    allowWrite,
    setAllowWrite,
    decide: decide.mutate,
    pendingDecision: decide.isPending ? decide.variables : null,
    // A native app's redirect leaves this tab open, so it says where to go next.
    finishedDecision: decide.isSuccess ? decide.variables : null,
  };
}
