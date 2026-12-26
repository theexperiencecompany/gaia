import type { MyIntegrationItem } from "@gaia/shared/api/generated";
import {
  getDisconnectDialogCopy,
  integrationOwnership,
} from "@gaia/shared/integrations";
import { useMutation } from "@tanstack/react-query";
import { View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { useConfirm } from "@/components/card-kit/notifications";
import { useSessionStore } from "@/lib/session";
import { useIntegrations } from "../hooks/useIntegrations";

/** Ends an integration, after saying what that does. */
export function RemoveIntegration({
  integration,
  onRemoved,
}: {
  integration: MyIntegrationItem;
  onRemoved: () => void;
}) {
  const { id, name, source, status } = integration;
  const userId = useSessionStore(({ session }) => session?.user.id);
  const { removeIntegration } = useIntegrations();
  const { confirm } = useConfirm();
  const { mutate, isPending, isError } = useMutation({
    mutationFn: () => removeIntegration(id),
    onSuccess: onRemoved,
  });
  const copy = getDisconnectDialogCopy(
    name,
    source === "custom",
    integrationOwnership(integration, userId).isOwnIntegration,
    status === "connected",
  );
  const ask = async () => {
    if (await confirm({ ...copy, isDestructive: true })) mutate();
  };
  return (
    <View className="gap-3">
      <Button
        variant="danger-soft"
        isPending={isPending}
        onPress={() => void ask()}
      >
        <Text>{copy.confirmText}</Text>
      </Button>
      {isError ? (
        <Text className="text-sm text-danger">
          {`Couldn't ${copy.confirmText.toLowerCase()} ${name}. Try again.`}
        </Text>
      ) : null}
    </View>
  );
}
