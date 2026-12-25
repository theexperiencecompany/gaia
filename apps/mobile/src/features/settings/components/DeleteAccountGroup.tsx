import {
  ACCOUNT_DELETION_COPY,
  accountDeletionOptions,
  deletionFacts,
} from "@gaia/shared/settings";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { Sheet } from "@/components/card-kit/sheet";
import { markDeletion } from "@/features/auth/auth-store";
import { accountDeletionApi } from "@/features/settings/settings-api";
import { ApiError } from "@/lib/api";
import { SettingsGroup } from "./SettingsGroup";
import { SettingsRow } from "./SettingsRow";

/** Deletes the signed-in account, after saying what that ends. Renders nothing where it is switched off. */
export function DeleteAccountGroup() {
  const [isOpen, setIsOpen] = useState(false);
  const queryClient = useQueryClient();
  const { data: status } = useQuery(accountDeletionOptions(accountDeletionApi));
  const { mutate, reset, isPending, error } = useMutation({
    mutationFn: accountDeletionApi.request,
    onSuccess: ({ erase_after }) => {
      queryClient.removeQueries();
      return markDeletion(erase_after);
    },
  });
  if (!status?.available) return null;

  const open = () => {
    reset();
    setIsOpen(true);
  };

  return (
    <>
      <SettingsGroup>
        <SettingsRow
          label={ACCOUNT_DELETION_COPY.row}
          detail={ACCOUNT_DELETION_COPY.rowDetail}
          isDanger
          onPress={open}
          testID="delete-account"
        />
      </SettingsGroup>
      <Sheet
        title={ACCOUNT_DELETION_COPY.confirmTitle}
        isOpen={isOpen}
        onClose={() => setIsOpen(false)}
        leading={
          <Button
            variant="ghost"
            inset="none"
            isDisabled={isPending}
            onPress={() => setIsOpen(false)}
          >
            <Text>{ACCOUNT_DELETION_COPY.cancel}</Text>
          </Button>
        }
        trailing={<View />}
        footer={
          <Button
            variant="danger"
            isPending={isPending}
            onPress={() => mutate()}
          >
            <Text className="text-white">{ACCOUNT_DELETION_COPY.confirm}</Text>
          </Button>
        }
      >
        {deletionFacts(status).map((fact) => (
          <Text key={fact} className="text-base text-zinc-300">
            {fact}
          </Text>
        ))}
        {error ? (
          <Text className="text-sm text-danger">
            {error instanceof ApiError
              ? error.message
              : ACCOUNT_DELETION_COPY.requestFailed}
          </Text>
        ) : null}
      </Sheet>
    </>
  );
}
