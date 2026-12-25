"use client";

import { Skeleton } from "@heroui/react";
import { PlusSignIcon } from "@icons";
import type {
  IntegrationAccountResponse,
  MyIntegrationItem,
} from "@shared/api/generated";
import { useState } from "react";

import { ConfirmationDialog } from "@/components/shared/ConfirmationDialog";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useIntegrationAccounts } from "@/features/integrations/hooks/useIntegrationAccounts";
import type { IntegrationConnectOptions } from "@/features/integrations/types";
import { IntegrationAccountRenameModal } from "./IntegrationAccountRenameModal";
import { IntegrationAccountRow } from "./IntegrationAccountRow";

interface IntegrationAccountsProps {
  integration: MyIntegrationItem;
  /** Starts a connect: a new account, or with accountId that expired account signed back in. */
  onConnect: (
    integrationId: string,
    options?: IntegrationConnectOptions,
  ) => Promise<unknown>;
}

/** The accounts connected to a Composio integration, the primary first among equals. */
export function IntegrationAccounts({
  integration,
  onConnect,
}: Readonly<IntegrationAccountsProps>) {
  const {
    accounts,
    maxAccounts,
    isLoading,
    pendingAccountId,
    makePrimary,
    rename,
    remove,
  } = useIntegrationAccounts(integration.id);
  const [removing, setRemoving] = useState<IntegrationAccountResponse | null>(
    null,
  );
  const [renaming, setRenaming] = useState<IntegrationAccountResponse | null>(
    null,
  );
  const [isAdding, setIsAdding] = useState(false);

  const addAccount = async () => {
    setIsAdding(true);
    try {
      await onConnect(integration.id);
    } finally {
      setIsAdding(false);
    }
  };

  if (isLoading) {
    return <Skeleton className="mt-3 h-12 w-full rounded-2xl" />;
  }
  if (accounts.length === 0) return null;

  const atLimit = accounts.length >= maxAccounts;

  return (
    <div className="mt-3 flex flex-col gap-2">
      <h2 className="text-sm font-medium text-ink-body">Accounts</h2>
      {accounts.map((account) => (
        <IntegrationAccountRow
          key={account.id}
          account={account}
          isPending={pendingAccountId === account.id}
          onMakePrimary={() => makePrimary(account.id)}
          onRename={() => setRenaming(account)}
          onReconnect={() =>
            onConnect(integration.id, { account_id: account.id })
          }
          onRemove={() => setRemoving(account)}
        />
      ))}
      <GaiaButton
        size="sm"
        variant="default-soft"
        isPending={isAdding}
        isDisabled={atLimit}
        onPress={addAccount}
      >
        <PlusSignIcon className="size-4" />
        {atLimit
          ? `${maxAccounts} accounts connected (the maximum)`
          : "Add another account"}
      </GaiaButton>

      <IntegrationAccountRenameModal
        key={renaming?.id ?? "closed"}
        account={renaming}
        onSave={rename}
        onClose={() => setRenaming(null)}
      />

      <ConfirmationDialog
        isOpen={removing !== null}
        title="Disconnect account"
        message={
          accounts.length === 1
            ? `Disconnect ${removing?.displayName}? It is your only ${integration.name} account, so ${integration.name} will be disconnected.`
            : `Disconnect ${removing?.displayName}? GAIA will stop using this ${integration.name} account.`
        }
        confirmText="Disconnect"
        cancelText="Cancel"
        variant="destructive"
        onConfirm={() => {
          if (removing) remove(removing.id);
          setRemoving(null);
        }}
        onCancel={() => setRemoving(null)}
      />
    </div>
  );
}
