"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useEffectEvent, useRef } from "react";
import { apiErrorMessage } from "@/lib/api/errorMessage";

import { integrationsApi } from "../api/integrationsApi";
import { integrationQueries } from "../api/queries";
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
  const { data: login = null } = useQuery({
    ...integrationQueries.cliLogin(integrationId),
    refetchInterval: ({ state }) =>
      isLiveLogin(state.data) ? CLI_LOGIN_POLL_MS : false,
  });
  const keep = (state: CliLoginState | null) =>
    queryClient.setQueryData(integrationKeys.cliLogin(integrationId), state);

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

  const reportConnected = useEffectEvent(onConnected);
  const reportedSession = useRef<string | null>(null);
  useEffect(() => {
    if (login?.phase !== "connected") return;
    if (reportedSession.current === login.sessionId) return;
    reportedSession.current = login.sessionId;
    invalidateIntegrationCaches(queryClient);
    reportConnected(login.accountLabel);
  }, [login, queryClient]);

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
