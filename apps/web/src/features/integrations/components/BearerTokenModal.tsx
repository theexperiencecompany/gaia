"use client";

import { Modal } from "@heroui/react";
import type { PublicIntegrationDetailResponse } from "@shared/api/generated";
import {
  connectOutcomeMessage,
  useConnectAttempt,
} from "@shared/cards/useConnectAttempt";
import { useCallback } from "react";
import { ConnectorConnect } from "@/features/integrations/components/ConnectorConnect";
import type {
  AddIntegrationOutcome,
  ConnectIntegrationOutcome,
  KeyCredentials,
} from "@/features/integrations/types";

/** What the modal connects: its ways in, and for a connector the hosts its credential can reach. */
interface KeyConnectTarget
  extends Pick<
    PublicIntegrationDetailResponse,
    "name" | "connectMethods" | "connector"
  > {
  id: string;
}

interface BearerTokenModalProps {
  isOpen: boolean;
  onClose: () => void;
  integration: KeyConnectTarget;
  /** Sends the key: the signed-in app connects, the marketplace adds and connects. */
  connect: (
    integrationId: string,
    credentials: KeyCredentials,
  ) => Promise<ConnectIntegrationOutcome | AddIntegrationOutcome>;
  /** The integration connected, by a key or a CLI sign-in; the modal then closes. */
  onConnected: (accountLabel: string | null) => void;
}

export const BearerTokenModal: React.FC<BearerTokenModalProps> = ({
  isOpen,
  onClose,
  integration,
  connect,
  onConnected,
}) => {
  const { id, name, connectMethods, connector } = integration;
  const {
    pending: isLoading,
    error,
    refused,
    start,
    settle,
    fail,
    clearError,
  } = useConnectAttempt();

  const handleClose = useCallback(() => {
    if (isLoading) return;
    clearError();
    onClose();
  }, [isLoading, clearError, onClose]);

  const handleSubmit = useCallback(
    async (credentials: KeyCredentials) => {
      start();
      try {
        const result = await connect(id, credentials);
        if (result.status !== "connected") {
          fail(connectOutcomeMessage(result));
          return;
        }
        settle();
        onConnected("accountLabel" in result ? result.accountLabel : null);
        onClose();
      } catch (e) {
        fail(e);
      }
    },
    [id, connect, onConnected, onClose, start, settle, fail],
  );

  const handleSignedIn = useCallback(
    (accountLabel: string) => {
      onConnected(accountLabel);
      onClose();
    },
    [onConnected, onClose],
  );

  return (
    <Modal
      isOpen={isOpen}
      onOpenChange={(open) => {
        if (!open) handleClose();
      }}
    >
      <Modal.Backdrop
        variant="blur"
        isDismissable={!isLoading}
        isKeyboardDismissDisabled={isLoading}
      >
        <Modal.Container placement="center" size="md">
          <Modal.Dialog className="shadow-none">
            <Modal.CloseTrigger aria-label="Close" />
            <Modal.Header className="flex flex-col gap-1">
              <Modal.Heading className="text-xl font-semibold">
                Connect {name}
              </Modal.Heading>
              <p className="text-sm font-normal text-ink-muted">
                {connector
                  ? connector.capability
                  : "Paste the API key this server gave you."}
              </p>
            </Modal.Header>

            <Modal.Body>
              <ConnectorConnect
                key={id}
                integrationId={id}
                integrationName={name}
                methods={connectMethods}
                connector={connector ?? null}
                size="md"
                submitLabel="Connect"
                isPending={isLoading}
                error={error}
                isRefused={refused}
                onSubmitKey={handleSubmit}
                onSignedIn={handleSignedIn}
                autoFocus
              />
            </Modal.Body>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
};
