import { ApiError } from "@shared/api";
import { useIsRestoring, useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useAuth } from "@/features/auth/hooks/useAuth";
import { connectedAppsApi } from "../api/connectedAppsApi";
import type { ConsentDecision } from "../types";

const HTTP_GONE = 410;

export function useConsentRequest(requestId: string | null) {
  const { isAuthenticated } = useAuth();
  const hasHydrated = !useIsRestoring();
  const [allowWriteChoice, setAllowWrite] = useState<boolean | null>(null);

  const query = useQuery({
    queryKey: ["connected-apps", "consent", requestId],
    queryFn: () => connectedAppsApi.getConsentPrompt(requestId ?? ""),
    enabled: Boolean(requestId) && isAuthenticated,
    retry: false,
  });

  const canOfferWrite = query.data?.offered === "read_write";
  // Starts at what the app asked for; the person can narrow it.
  const allowWrite = canOfferWrite && (allowWriteChoice ?? true);

  const decide = useMutation({
    mutationFn: (decision: ConsentDecision) =>
      decision === "approve"
        ? connectedAppsApi.approve(
            requestId ?? "",
            allowWrite ? "read_write" : "read",
          )
        : connectedAppsApi.decline(requestId ?? ""),
    // A full navigation: the redirect URL belongs to the app, not to this site.
    onSuccess: ({ redirect_url }) => window.location.assign(redirect_url),
  });

  return {
    hasHydrated,
    isAuthenticated,
    prompt: query.data,
    isLoading: query.isLoading,
    isExpired:
      !requestId ||
      (query.error instanceof ApiError && query.error.status === HTTP_GONE),
    loadFailed: query.isError,
    retry: query.refetch,
    canOfferWrite,
    allowWrite,
    setAllowWrite,
    decide: decide.mutate,
    // Stays pending after success, while the browser leaves for the app.
    pendingDecision:
      decide.isPending || decide.isSuccess ? decide.variables : null,
  };
}
