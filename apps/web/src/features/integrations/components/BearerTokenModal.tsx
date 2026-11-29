"use client";

import { Modal } from "@heroui/react";
import type { ConnectorCardInfo } from "@shared/api/generated";
import { useCallback, useState } from "react";
import { ConnectorConnect } from "@/features/integrations/components/ConnectorConnect";
import type {
  ConnectMethod,
  KeyCredentials,
} from "@/features/integrations/types";

interface BearerTokenModalProps {
  isOpen: boolean;
  onClose: () => void;
  integrationId: string;
  integrationName: string;
  /** The ways to connect, best first, as the server lists them. */
  methods: ConnectMethod[];
  /** Set for a connector: the hosts its credential can reach. */
  connector?: ConnectorCardInfo | null;
  onSubmit: (
    integrationId: string,
    credentials: KeyCredentials,
  ) => Promise<void>;
  /** A connector's CLI sign-in the server finished; the modal then closes. */
  onSignedIn: (accountLabel: string) => void;
}

export const BearerTokenModal: React.FC<BearerTokenModalProps> = ({
  isOpen,
  onClose,
  integrationId,
  integrationName,
  methods,
  connector,
  onSubmit,
  onSignedIn,
}) => {
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleClose = useCallback(() => {
    if (isLoading) return;
    setError(null);
    onClose();
  }, [isLoading, onClose]);

  const handleSubmit = useCallback(
    async (credentials: KeyCredentials) => {
      setIsLoading(true);
      setError(null);
      try {
        await onSubmit(integrationId, credentials);
        setIsLoading(false);
        onClose();
      } catch (e) {
        setIsLoading(false);
        setError(e instanceof Error ? e.message : "Connection failed");
      }
    },
    [integrationId, onSubmit, onClose],
  );

  const handleSignedIn = useCallback(
    (accountLabel: string) => {
      onSignedIn(accountLabel);
      onClose();
    },
    [onSignedIn, onClose],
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
                Connect {integrationName}
              </Modal.Heading>
              <p className="text-sm font-normal text-zinc-400">
                {connector
                  ? connector.capability
                  : "Enter your API key / Bearer Token to connect"}
              </p>
            </Modal.Header>

            <Modal.Body>
              <ConnectorConnect
                integrationId={integrationId}
                integrationName={integrationName}
                methods={methods}
                connector={connector ?? null}
                size="md"
                submitLabel="Connect"
                isPending={isLoading}
                error={error}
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
