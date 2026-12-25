import type { IntegrationAccountResponse } from "@gaia/shared/api/generated";
import { disconnectAccountMessage } from "@gaia/shared/integrations";
import { useState } from "react";
import { View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { Field } from "@/components/card-kit/field";
import { Skeleton, Spinner } from "@/components/card-kit/loading";
import { useConfirm } from "@/components/card-kit/notifications";
import { showActions } from "@/components/card-kit/show-actions";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { useIntegrationAccounts } from "../hooks/useIntegrationAccounts";

interface IntegrationAccountsProps {
  integrationId: string;
  name: string;
  isConnecting: boolean;
  /** A new account, or an expired one signed back in. */
  onConnect: (accountId?: string) => void;
}

function accountDetail({
  status,
  isPrimary,
  nickname,
  label,
}: IntegrationAccountResponse): string | undefined {
  const parts = [
    nickname ? label : null,
    isPrimary ? "Primary" : null,
    status === "expired" ? "Signed out" : null,
  ].filter((part) => part !== null);
  return parts.length > 0 ? parts.join(", ") : undefined;
}

/** The accounts GAIA uses in one integration, and what can be done with each. */
export function IntegrationAccounts({
  integrationId,
  name,
  isConnecting,
  onConnect,
}: IntegrationAccountsProps) {
  const list = useIntegrationAccounts(integrationId);
  const { confirm } = useConfirm();
  const [renaming, setRenaming] = useState<{
    id: string;
    nickname: string;
  } | null>(null);

  if (list.isPending) return <Skeleton className="h-14 w-full rounded-3xl" />;
  if (list.isError)
    return (
      <View className="flex-row items-center justify-between gap-3">
        <Text className="text-sm text-ink-muted">
          Couldn't load your accounts.
        </Text>
        <Button
          size="sm"
          variant="secondary"
          onPress={() => void list.refetch()}
        >
          <Text>Try again</Text>
        </Button>
      </View>
    );
  if (list.accounts.length === 0) return null;

  const disconnect = async ({
    id,
    displayName,
  }: IntegrationAccountResponse) => {
    const isSure = await confirm({
      title: "Disconnect account",
      message: disconnectAccountMessage(
        displayName,
        name,
        list.accounts.length === 1,
      ),
      confirmText: "Disconnect",
      isDestructive: true,
    });
    if (isSure) list.remove(id);
  };

  const openAccount = (account: IntegrationAccountResponse) => {
    const { id, displayName, isPrimary, nickname, status } = account;
    const signIn = {
      id: "reconnect",
      label: "Reconnect",
      onPress: () => onConnect(id),
    };
    const makePrimary = {
      id: "primary",
      label: "Make primary",
      onPress: () => list.update({ id, isPrimary: true }),
    };
    showActions(
      [
        ...(status === "expired" ? [signIn] : isPrimary ? [] : [makePrimary]),
        {
          id: "rename",
          label: "Rename",
          onPress: () => setRenaming({ id, nickname: nickname ?? "" }),
        },
        {
          id: "disconnect",
          label: "Disconnect",
          isDestructive: true,
          onPress: () => void disconnect(account),
        },
      ],
      () => undefined,
      displayName,
    );
  };

  const saveName = () => {
    if (!renaming) return;
    list.update({ id: renaming.id, nickname: renaming.nickname.trim() });
    setRenaming(null);
  };
  const isFull = list.accounts.length >= list.maxAccounts;

  return (
    <View className="gap-3">
      <Text className="text-sm font-medium text-ink-muted">Accounts</Text>
      <SettingsGroup
        footer={
          isFull
            ? `${list.maxAccounts} accounts is the most ${name} can have here.`
            : undefined
        }
      >
        {list.accounts.map((account) => (
          <SettingsRow
            key={account.id}
            testID={`account-${account.id}`}
            label={account.displayName}
            detail={accountDetail(account)}
            trailing={
              list.changingId === account.id ? <Spinner size="sm" /> : null
            }
            onPress={() => openAccount(account)}
          />
        ))}
      </SettingsGroup>
      {renaming ? (
        <View className="gap-3">
          <Field
            label="Account name"
            value={renaming.nickname}
            onChange={(nickname) => setRenaming({ ...renaming, nickname })}
            onSubmit={saveName}
          />
          <View className="flex-row gap-2">
            <Button variant="secondary" onPress={() => setRenaming(null)}>
              <Text>Cancel</Text>
            </Button>
            <Button onPress={saveName}>
              <Text>Save</Text>
            </Button>
          </View>
        </View>
      ) : null}
      {list.changeFailed ? (
        <Text className="text-sm text-danger">
          That didn't work. Try again.
        </Text>
      ) : null}
      {isFull ? null : (
        <Button
          variant="secondary"
          isPending={isConnecting}
          onPress={() => onConnect()}
        >
          <Text>Add another account</Text>
        </Button>
      )}
    </View>
  );
}
