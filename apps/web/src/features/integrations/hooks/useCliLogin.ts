"use client";

import {
  useIsMutating,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useCallback, useSyncExternalStore } from "react";
import { apiErrorMessage } from "@/lib/api/errorMessage";

import { integrationsApi } from "../api/integrationsApi";
import { integrationKeys, invalidateIntegrationCaches } from "../api/queryKeys";
import { CLI_LOGIN_POLL_MS } from "../constants/connect";
import type { CliLoginState } from "../types";
import { isLiveLogin } from "../utils/connectMethods";

type ConnectedLogin = Extract<CliLoginState, { phase: "connected" }>;

/** Whether next is a sign-in that connected since previous: a first one, or a new session's. */
function connectedSince(
  previous: CliLoginState | null | undefined,
  next: CliLoginState | null,
): next is ConnectedLogin {
  return (
    next?.phase === "connected" &&
    (previous?.phase !== "connected" || previous.sessionId !== next.sessionId)
  );
}

const startKey = (integrationId: string) => [
  ...integrationKeys.cliLogin(integrationId),
  "start",
];

const START_FAILED = "Couldn't start the sign-in. Try again.";
const CODE_FAILED = "Couldn't send that code. Try again.";

/**
 * A connector's CLI sign-in as the server runs it: start, the code typed back, cancel,
 * and the live phase polled until it ends. A sign-in that connects while this hook is
 * watching refreshes the integration caches and reports its account once, as a key
 * connect does; one it finds already connected on a visit reports nothing.
 */
export function useCliLogin(
  integrationId: string,
  onConnected: (accountLabel: string) => void,
) {
  const queryClient = useQueryClient();
  const key = integrationKeys.cliLogin(integrationId);
  const cached = () => queryClient.getQueryData<CliLoginState | null>(key);
  const announce = (connected: ConnectedLogin) => {
    // cached first: the invalidation below re-reads this key, and must see it already connected
    queryClient.setQueryData(key, connected);
    invalidateIntegrationCaches(queryClient);
    onConnected(connected.accountLabel);
  };
  // A start or code reply is the user's own action, so a connect it carries is observed.
  const keep = (state: CliLoginState | null) => {
    if (connectedSince(cached(), state)) {
      announce(state);
      return;
    }
    queryClient.setQueryData(key, state);
  };

  const { data: login = null } = useQuery({
    queryKey: key,
    // Only a poll that finds a live sign-in connected is a transition; a cold read is a revisit.
    queryFn: async () => {
      const previous = cached();
      const next = await integrationsApi.getCliLogin(integrationId);
      if (isLiveLogin(previous) && connectedSince(previous, next)) {
        announce(next);
      }
      return next;
    },
    refetchInterval: ({ state }) =>
      isLiveLogin(state.data) ? CLI_LOGIN_POLL_MS : false,
  });

  const start = useMutation({
    mutationKey: startKey(integrationId),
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

/** Whether a CLI sign-in is starting or under way, read from what the flow already holds, for the card status chip. */
export function useIsSigningIn(integrationId: string): boolean {
  const queryClient = useQueryClient();
  const starting = useIsMutating({ mutationKey: startKey(integrationId) }) > 0;
  // A cache read, not an observer: an observer without the flow's queryFn would become the
  // options the query's next refetch runs with.
  const subscribe = useCallback(
    (onChange: () => void) => queryClient.getQueryCache().subscribe(onChange),
    [queryClient],
  );
  const read = () =>
    queryClient.getQueryData<CliLoginState | null>(
      integrationKeys.cliLogin(integrationId),
    );
  const login = useSyncExternalStore(subscribe, read, read);
  return starting || isLiveLogin(login);
}
