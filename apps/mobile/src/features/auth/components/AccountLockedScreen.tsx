import {
  ACCOUNT_DELETION_COPY,
  accountDeletionOptions,
  lockedAccountMessage,
  restoreFacts,
} from "@gaia/shared/settings";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Image } from "expo-image";
import { View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { toast } from "sonner-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { markDeletion } from "@/features/auth/auth-store";
import { confirmSignOut } from "@/features/auth/confirm-sign-out";
import { accountDeletionApi } from "@/features/settings/settings-api";
import { ApiError } from "@/lib/api";

interface AccountLockedScreenProps {
  eraseAfter: string;
}

/** All a person sees of GAIA while their account waits to be erased: when, and the way back. */
export function AccountLockedScreen({ eraseAfter }: AccountLockedScreenProps) {
  const insets = useSafeAreaInsets();
  const queryClient = useQueryClient();
  const { data: status } = useQuery(accountDeletionOptions(accountDeletionApi));
  const {
    mutate: restore,
    isPending,
    error,
  } = useMutation({
    mutationFn: accountDeletionApi.restore,
    onSuccess: async () => {
      queryClient.removeQueries();
      await markDeletion(null);
      toast.success(ACCOUNT_DELETION_COPY.restored);
    },
  });

  return (
    <View
      testID="account-locked"
      className="flex-1 bg-[#111111] px-6"
      style={{ paddingTop: insets.top, paddingBottom: insets.bottom + 16 }}
    >
      <View className="flex-1 items-center justify-center gap-4">
        <Image
          source={require("@/assets/icons/gaialogo-mark.png")}
          style={{ width: 56, height: 56 }}
          contentFit="contain"
        />
        <Text className="text-center text-2xl font-semibold">
          {ACCOUNT_DELETION_COPY.lockedTitle}
        </Text>
        <Text className="text-center text-base text-zinc-300">
          {lockedAccountMessage(eraseAfter)}
        </Text>
        {status
          ? restoreFacts(status).map((fact) => (
              <Text key={fact} className="text-center text-sm text-zinc-400">
                {fact}
              </Text>
            ))
          : null}
        {error ? (
          <Text className="text-center text-sm text-danger">
            {error instanceof ApiError
              ? error.message
              : ACCOUNT_DELETION_COPY.restoreFailed}
          </Text>
        ) : null}
      </View>
      <View className="gap-3">
        <Button
          variant="primary"
          isPending={isPending}
          onPress={() => restore()}
        >
          <Text className="text-black">{ACCOUNT_DELETION_COPY.restore}</Text>
        </Button>
        <Button variant="ghost" isDisabled={isPending} onPress={confirmSignOut}>
          <Text>{ACCOUNT_DELETION_COPY.signOut}</Text>
        </Button>
      </View>
    </View>
  );
}
