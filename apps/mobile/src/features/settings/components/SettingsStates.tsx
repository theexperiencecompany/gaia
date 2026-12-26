import { View } from "react-native";
import { Skeleton } from "@/components/card-kit/loading";
import { GaiaNote } from "@/features/mascot/notes/GaiaNote";
import { failureNote } from "@/features/mascot/notes/notes";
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

/** A page that did not load, with GAIA to say so. */
export function SettingsError({
  onRetry,
  error,
}: {
  onRetry: () => void;
  error?: unknown;
}) {
  return (
    <GaiaNote
      testID="settings-failed"
      {...failureNote(error)}
      action={{ label: "Try again", onPress: onRetry }}
    />
  );
}
