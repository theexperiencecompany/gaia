import { type ReactNode, use } from "react";
import { View } from "react-native";
import { Text } from "@/components/card-kit/elements";
import { cn } from "@/lib/utils";
import { InSheet } from "@/ui/in-sheet";

interface SettingsGroupProps {
  /** What the rows have in common, above the panel. */
  title?: string;
  /** What changes the panel, across from its title. */
  control?: ReactNode;
  /** A short explanation under the panel. */
  footer?: string;
  children: ReactNode;
}

export function SettingsGroup({
  title,
  control,
  footer,
  children,
}: SettingsGroupProps) {
  const isInSheet = use(InSheet);
  return (
    <View className="gap-2">
      {title ? (
        <View className="flex-row items-center justify-between gap-3 pl-4">
          <View accessible accessibilityRole="header" className="shrink">
            <Text className="text-sm font-medium text-ink-muted">{title}</Text>
          </View>
          {control}
        </View>
      ) : null}
      <View
        className={cn(
          "overflow-hidden rounded-3xl py-1",
          isInSheet ? "bg-raised" : "bg-card",
        )}
      >
        {children}
      </View>
      {footer ? (
        <Text className="px-4 text-sm text-ink-muted">{footer}</Text>
      ) : null}
    </View>
  );
}
