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
      <View className="overflow-hidden rounded-3xl bg-card py-1">
        {children}
      </View>
      {footer ? (
        <Text className="px-4 text-sm text-ink-muted">{footer}</Text>
      ) : null}
    </View>
  );
}
