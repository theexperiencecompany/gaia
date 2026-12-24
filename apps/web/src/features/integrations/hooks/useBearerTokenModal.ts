"use client";

import type {
  ConnectorCardInfo,
  MyIntegrationItem,
} from "@shared/api/generated";
import { connectOutcomeMessage } from "@shared/cards/useConnectAttempt";
import { useCallback, useState } from "react";
import type {
  AddIntegrationOutcome,
  ConnectIntegrationOutcome,
  ConnectMethod,
  KeyCredentials,
} from "../types";

/** Either endpoint's answer: native `connect` or community `add`. */
type BearerConnectResult = ConnectIntegrationOutcome | AddIntegrationOutcome;

/** The integration the modal connects: its ways in, and for a connector the hosts its credential can reach. */
type BearerTarget = Pick<MyIntegrationItem, "id" | "name" | "connectMethods"> &
  Partial<Pick<MyIntegrationItem, "connector">>;

/** What the modal's site learns once the integration connected, by a key or a CLI sign-in. */
export interface BearerConnected {
  integrationId: string;
  integrationName: string;
  accountLabel: string | null;
}

interface UseBearerTokenModalOptions {
  /**
   * Performs the key connection for the given integration. Sites differ in
   * which endpoint they hit (native `connect` vs community `add`).
   */
  connect: (
    integrationId: string,
    credentials: KeyCredentials,
  ) => Promise<BearerConnectResult>;
  /**
   * Runs once the connection succeeds: site-specific success handling such as
   * a toast, cache invalidation, or navigation.
   */
  onConnected: (connected: BearerConnected) => void;
}

/**
 * Single source of truth for the key connect modal. Owns the open/close state
 * (which integration the modal is for), a `submit` shaped for
 * `BearerTokenModal.onSubmit` that runs the supplied `connect` and throws on
 * anything but connected so the modal shows the error inline and stays open,
 * and `signedIn` for a CLI sign-in the server finished.
 */
export function useBearerTokenModal({
  connect,
  onConnected,
}: UseBearerTokenModalOptions) {
  const [isOpen, setIsOpen] = useState(false);
  const [integrationId, setIntegrationId] = useState("");
  const [integrationName, setIntegrationName] = useState("");
  const [methods, setMethods] = useState<ConnectMethod[]>([]);
  const [connector, setConnector] = useState<ConnectorCardInfo | null>(null);

  const open = useCallback((target: BearerTarget) => {
    setIntegrationId(target.id);
    setIntegrationName(target.name);
    setMethods(target.connectMethods);
    setConnector(target.connector ?? null);
    setIsOpen(true);
  }, []);

  const close = useCallback(() => setIsOpen(false), []);

  const submit = useCallback(
    async (id: string, credentials: KeyCredentials) => {
      const result = await connect(id, credentials);
      if (result.status === "connected") {
        onConnected({
          integrationId: id,
          integrationName,
          accountLabel: "accountLabel" in result ? result.accountLabel : null,
        });
        return;
      }
      throw new Error(connectOutcomeMessage(result));
    },
    [connect, onConnected, integrationName],
  );

  const signedIn = useCallback(
    (accountLabel: string) =>
      onConnected({ integrationId, integrationName, accountLabel }),
    [onConnected, integrationId, integrationName],
  );

  return {
    isOpen,
    integrationId,
    integrationName,
    methods,
    connector,
    open,
    close,
    submit,
    signedIn,
  };
}
