import type { ReactNode } from "react";
import { View } from "react-native";
import { Text } from "@/components/card-kit/elements";

interface SettingsGroupProps {
  /** What the rows have in common, above the panel. */
  title?: string;
  /** A short explanation under the panel. */
  footer?: string;
  children: ReactNode;
}

export function SettingsGroup({ title, footer, children }: SettingsGroupProps) {
  return (
    <View className="gap-2">
      {title ? (
        <View accessible accessibilityRole="header" className="px-4">
          <Text className="text-sm font-medium text-zinc-400">{title}</Text>
        </View>
      ) : null}
      <View className="overflow-hidden rounded-3xl bg-zinc-800/60 py-1">
        {children}
      </View>
      {footer ? (
        <Text className="px-4 text-sm text-zinc-400">{footer}</Text>
      ) : null}
    </View>
  );
}
