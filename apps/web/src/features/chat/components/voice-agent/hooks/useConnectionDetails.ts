import type { TemporarySend, VoiceTokenResponse } from "@shared/api/generated";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo, useState } from "react";

import { useTemporaryChatStore } from "@/features/chat/live/temporaryChat";
import { api } from "@/lib/api/typed";

function decodeJwtPayload(token: string) {
  if (!token) return {};
  const payload = token.split(".")[1];
  // Add padding if needed
  const base64 = payload.replace(/-/g, "+").replace(/_/g, "/");
  const padded = base64.padEnd(
    base64.length + ((4 - (base64.length % 4)) % 4),
    "=",
  );
  const decoded = atob(padded);
  return JSON.parse(decoded);
}

function isTokenExpired(token: string, offsetMs = 60000) {
  const payload = decodeJwtPayload(token);
  if (!payload.exp) return true;
  const expiresAt = payload.exp * 1000 - offsetMs;
  return Date.now() > expiresAt;
}

const ONE_MINUTE_IN_MILLISECONDS = 60 * 1000;

/**
 * How long a fetched token is reused without a refetch. Tokens live much
 * longer than this; the JWT-expiry guard below still forces a refresh for a
 * genuinely stale token. Non-zero so an intent prefetch (e.g. hovering the
 * voice button) is actually consumed by the session instead of double-minting
 * — every /token call burns a voice_mode rate-limit credit.
 */
const CONNECTION_DETAILS_STALE_TIME_MS = 2 * 60 * 1000;

/** Response of GET /token. */
export type ConnectionDetails = VoiceTokenResponse;

const fetchDetails = async (
  conversationId?: string,
  temporary?: TemporarySend,
  // Hover-intent prefetch is best-effort background work — suppress its toast so
  // a failed prefetch never surfaces a user-facing error (the foreground session
  // start still toasts on failure).
  silent = false,
): Promise<ConnectionDetails> => {
  return api.get("/api/v1/token", {
    query: { conversationId, temporary },
    errorMessage: "Failed to initiate livekit room",
    silent,
  });
};

const detailsKey = (conversationId?: string, temporary?: TemporarySend) =>
  [
    "connectionDetails",
    conversationId ?? "default",
    temporary ?? "ordinary",
  ] as const;

/** What the call's turns say of the temporary chat it starts or goes on in; undefined in an ordinary one. */
const useTemporaryCall = (): TemporarySend | undefined =>
  useTemporaryChatStore(
    ({ next, chat }) => next ?? (chat ? "continue" : undefined),
  );

/**
 * Prefetch the session token on intent (voice-button hover) so the actual
 * session start consumes the cached result instead of paying the /token
 * round trip. Callers must gate on subscription — the endpoint is
 * rate-limited per plan.
 */
export function usePrefetchConnectionDetails(conversationId?: string) {
  const queryClient = useQueryClient();
  const temporary = useTemporaryCall();
  return useCallback(() => {
    queryClient
      .prefetchQuery({
        queryKey: detailsKey(conversationId, temporary),
        queryFn: () => fetchDetails(conversationId, temporary, true),
        staleTime: CONNECTION_DETAILS_STALE_TIME_MS,
      })
      .catch(() => {
        /* prefetch is best-effort: failures surface via the real useQuery at session start */
      });
  }, [queryClient, conversationId, temporary]);
}

export default function useConnectionDetails(
  conversationId?: string | undefined,
) {
  const queryClient = useQueryClient();
  // Frozen for the call, as the conversation is: the chat opens as it was when the call began.
  const [temporary] = useState(useTemporaryCall());
  const queryKey = useMemo(
    () => detailsKey(conversationId, temporary),
    [conversationId, temporary],
  );

  const { data: connectionDetails = null } = useQuery({
    queryKey,
    queryFn: () => fetchDetails(conversationId, temporary),
    staleTime: CONNECTION_DETAILS_STALE_TIME_MS,
    gcTime: 5 * 60 * 1000,
    refetchOnWindowFocus: false,
    refetchOnMount: true,
  });

  const refreshConnectionDetails = useCallback(async () => {
    const result = await queryClient.fetchQuery({
      queryKey,
      queryFn: () => fetchDetails(conversationId, temporary),
      staleTime: 0,
    });
    return result;
  }, [queryClient, queryKey, conversationId, temporary]);

  const isConnectionDetailsExpired = useCallback(() => {
    const token = connectionDetails?.participantToken;
    if (!token) {
      return true;
    }
    return isTokenExpired(token, ONE_MINUTE_IN_MILLISECONDS);
  }, [connectionDetails?.participantToken]);

  const existingOrRefreshConnectionDetails = useCallback(async () => {
    if (isConnectionDetailsExpired() || !connectionDetails) {
      return refreshConnectionDetails();
    }
    return connectionDetails;
  }, [connectionDetails, refreshConnectionDetails, isConnectionDetailsExpired]);

  return {
    connectionDetails,
    refreshConnectionDetails,
    existingOrRefreshConnectionDetails,
  };
}
