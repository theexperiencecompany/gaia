import { ApiError } from "@shared/api";
import {
  keepPreviousData,
  useIsRestoring,
  useMutation,
  useQuery,
} from "@tanstack/react-query";
import { useState } from "react";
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
  const [allowWriteChoice, setAllowWriteChoice] = useState<boolean | null>(
    null,
  );

  // The plan is in the key: an upgrade made from this page asks the server again.
  const query = useQuery({
    queryKey: ["connected-apps", "consent", requestId, isPaid],
    queryFn: () => connectedAppsApi.getConsentPrompt(requestId ?? ""),
    enabled: Boolean(requestId) && isAuthenticated,
    placeholderData: keepPreviousData,
    retry: false,
  });

  const canOfferWrite = query.data?.offered === "read_write";
  // Starts at what the app asked for; the person can narrow it.
  const allowWrite = canOfferWrite && (allowWriteChoice ?? true);

  const access = allowWrite ? "read_write" : "read";

  const decide = useMutation({
    mutationFn: async (decision: ConsentDecision) => {
      const { redirect_url } =
        decision === "approve"
          ? await connectedAppsApi.approve(requestId ?? "", access)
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
    setAllowWrite: setAllowWriteChoice,
    decide: decide.mutate,
    pendingDecision: decide.isPending ? decide.variables : null,
    // A native app's redirect leaves this tab open, so it says where to go next.
    finishedDecision: decide.isSuccess ? decide.variables : null,
  };
}
