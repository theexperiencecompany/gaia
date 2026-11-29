"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiErrorMessage } from "@/lib/api/errorMessage";

import { integrationsApi } from "../api/integrationsApi";
import { integrationKeys, invalidateIntegrationCaches } from "../api/queryKeys";
import { CLI_LOGIN_POLL_MS } from "../constants/connect";
import type { CliLoginState } from "../types";
import { isLiveLogin } from "../utils/connectMethods";

const START_FAILED = "Couldn't start the sign-in. Try again.";
const CODE_FAILED = "Couldn't send that code. Try again.";

/**
 * A connector's CLI sign-in as the server runs it: start, the code typed back, cancel,
 * and the live phase polled until it ends. A sign-in that connects refreshes the
 * integration caches and reports its account once, as a key connect does.
 */
export function useCliLogin(
  integrationId: string,
  onConnected: (accountLabel: string) => void,
) {
  const queryClient = useQueryClient();
  const key = integrationKeys.cliLogin(integrationId);
  const receive = (next: CliLoginState | null) => {
    const previous = queryClient.getQueryData<CliLoginState | null>(key);
    const isNewConnect =
      next?.phase === "connected" &&
      (previous?.phase !== "connected" ||
        previous.sessionId !== next.sessionId);
    if (isNewConnect) {
      // cached first: the invalidation below re-reads this key, and must see it already connected
      queryClient.setQueryData(key, next);
      invalidateIntegrationCaches(queryClient);
      onConnected(next.accountLabel);
    }
    return next;
  };
  const keep = (state: CliLoginState | null) =>
    queryClient.setQueryData(key, receive(state));

  const { data: login = null } = useQuery({
    queryKey: key,
    queryFn: async () =>
      receive(await integrationsApi.getCliLogin(integrationId)),
    refetchInterval: ({ state }) =>
      isLiveLogin(state.data) ? CLI_LOGIN_POLL_MS : false,
  });

  const start = useMutation({
    mutationFn: () => integrationsApi.startCliLogin(integrationId),
    onSuccess: keep,
  });
  const code = useMutation({
    mutationFn: ({ sessionId, value }: { sessionId: string; value: string }) =>
      integrationsApi.submitCliLoginCode(integrationId, {
        sessionId,
        code: value,
      }),
    onSuccess: keep,
  });
  const cancel = useMutation({
    mutationFn: () => integrationsApi.cancelCliLogin(integrationId),
    onSuccess: keep,
  });

  return {
    login,
    start: () => start.mutate(),
    isStarting: start.isPending,
    startError: start.error
      ? (apiErrorMessage(start.error) ?? START_FAILED)
      : null,
    submitCode: (sessionId: string, value: string) =>
      code.mutate({ sessionId, value }),
    isSubmittingCode: code.isPending,
    codeError: code.error ? (apiErrorMessage(code.error) ?? CODE_FAILED) : null,
    cancel: () => cancel.mutate(),
    isCancelling: cancel.isPending,
  };
}
