import type { ReactNode } from "react";
import { View } from "react-native";
import { Text } from "@/components/card-kit/elements";

interface SettingsGroupProps {
  /** A short explanation under the panel. */
  footer?: string;
  children: ReactNode;
}

export function SettingsGroup({ footer, children }: SettingsGroupProps) {
  return (
    <View className="gap-2">
      <View className="overflow-hidden rounded-3xl bg-zinc-800/60 py-1">
        {children}
      </View>
      {footer ? (
        <Text className="px-4 text-sm text-zinc-400">{footer}</Text>
      ) : null}
    </View>
  );
}
