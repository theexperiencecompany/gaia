import { useQueryClient } from "@tanstack/react-query";
import { forwardRef, useCallback, useImperativeHandle, useState } from "react";
import { ActivityIndicator, Pressable, TextInput, View } from "react-native";
import { BottomSheet } from "@/components/ui/bottom-sheet";
import { Button } from "@/components/ui/native-kit";
import { Text } from "@/components/ui/text";
import { connectIntegrationWithToken } from "../api/integrations-api";

export interface BearerTokenSheetConfig {
  integrationId: string;
  integrationName: string;
  iconUrl?: string;
  docsUrl?: string;
}

export interface BearerTokenSheetRef {
  open: (config: BearerTokenSheetConfig) => void;
  close: () => void;
}

interface BearerTokenSheetProps {
  onSuccess?: (integrationId: string) => void;
}

/** Small API-key entry sheet used by integration tool cards. */
export const BearerTokenSheet = forwardRef<
  BearerTokenSheetRef,
  BearerTokenSheetProps
>(({ onSuccess }, ref) => {
  const queryClient = useQueryClient();
  const [isOpen, setIsOpen] = useState(false);
  const [config, setConfig] = useState<BearerTokenSheetConfig | null>(null);
  const [token, setToken] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useImperativeHandle(ref, () => ({
    open: (next) => {
      setConfig(next);
      setToken("");
      setError(null);
      setIsLoading(false);
      setIsOpen(true);
    },
    close: () => setIsOpen(false),
  }));

  const handleConnect = useCallback(async () => {
    if (!config || !token.trim() || isLoading) return;
    setIsLoading(true);
    setError(null);
    const result = await connectIntegrationWithToken(
      config.integrationId,
      token.trim(),
    );
    setIsLoading(false);
    if (result.success) {
      onSuccess?.(config.integrationId);
      void queryClient.invalidateQueries({ queryKey: ["integrations"] });
      setIsOpen(false);
    } else {
      setError(
        result.error ?? "Connection failed. Check the token and try again.",
      );
    }
  }, [config, token, isLoading, onSuccess, queryClient]);

  return (
    <BottomSheet isOpen={isOpen} onOpenChange={setIsOpen}>
      <BottomSheet.Portal>
        <BottomSheet.Overlay />
        <BottomSheet.Content>
          <View className="px-5 pt-2">
            <Text className="text-zinc-100 text-lg font-semibold">
              Connect {config?.integrationName ?? "integration"}
            </Text>
            <Text className="text-zinc-400 text-sm mt-1">
              Paste the API key or bearer token for this integration.
            </Text>
            <TextInput
              value={token}
              onChangeText={setToken}
              placeholder="Bearer token"
              placeholderTextColor="#71717a"
              autoCapitalize="none"
              autoCorrect={false}
              secureTextEntry
              className="mt-4 rounded-xl bg-zinc-900 px-4 py-3 text-zinc-100 text-base"
            />
            {error ? (
              <Text className="text-red-400 text-sm mt-2">{error}</Text>
            ) : null}
            <View className="flex-row justify-end gap-3 mt-5">
              <Button
                variant="secondary"
                size="md"
                onPress={() => setIsOpen(false)}
                isDisabled={isLoading}
              >
                <Button.Label>Cancel</Button.Label>
              </Button>
              <Button
                variant="primary"
                size="md"
                onPress={() => void handleConnect()}
                isDisabled={!token.trim() || isLoading}
              >
                {isLoading ? (
                  <ActivityIndicator size="small" color="#000000" />
                ) : (
                  <Button.Label>Connect</Button.Label>
                )}
              </Button>
            </View>
          </View>
        </BottomSheet.Content>
      </BottomSheet.Portal>
    </BottomSheet>
  );
});

BearerTokenSheet.displayName = "BearerTokenSheet";

export function PressableClose({
  onPress,
  children,
}: {
  onPress: () => void;
  children: React.ReactNode;
}) {
  return <Pressable onPress={onPress}>{children}</Pressable>;
}
