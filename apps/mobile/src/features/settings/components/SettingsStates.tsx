import { View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { Skeleton } from "@/components/card-kit/loading";
import { SettingsGroup } from "./SettingsGroup";

export function SettingsSkeleton({ rows = 4 }: { rows?: number }) {
  return (
    <SettingsGroup>
      {Array.from({ length: rows }, (_, row) => row).map((row) => (
        <View key={row} className="h-[52px] flex-row items-center gap-3 px-4">
          <Skeleton className="size-7 rounded-lg" />
          <Skeleton className="h-4 w-40 rounded-full" />
        </View>
      ))}
    </SettingsGroup>
  );
}

export function SettingsError({ onRetry }: { onRetry: () => void }) {
  return (
    <SettingsGroup>
      <View className="items-center gap-3 px-4 py-6">
        <Text className="text-ink-muted">Couldn't load</Text>
        <Button variant="secondary" size="sm" shape="pill" onPress={onRetry}>
          <Text>Try again</Text>
        </Button>
      </View>
    </SettingsGroup>
  );
}
