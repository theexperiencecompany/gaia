import { ChevronRight } from "@gaia/shared/cards/brand-icons";
import type { ReactNode } from "react";
import { Pressable, View } from "react-native";
import { Text } from "@/components/card-kit/elements";
import { cn } from "@/lib/utils";

export interface SettingsRowProps {
  label: string;
  detail?: string;
  icon?: ReactNode;
  trailing?: ReactNode;
  /** The row opens another screen. */
  pushes?: boolean;
  isDanger?: boolean;
  isDisabled?: boolean;
  onPress?: () => void;
  testID?: string;
}

export function SettingsRow({
  label,
  detail,
  icon,
  trailing,
  pushes = false,
  isDanger = false,
  isDisabled = false,
  onPress,
  testID,
}: SettingsRowProps) {
  return (
    <Pressable
      accessibilityRole={onPress ? "button" : undefined}
      testID={testID}
      onPress={onPress}
      disabled={isDisabled || !onPress}
      // A row holding a control must leave it reachable to screen readers.
      accessible={Boolean(onPress)}
      className={cn(
        "min-h-[52px] flex-row items-center gap-3 px-4 py-2.5 active:bg-zinc-700/40",
        isDisabled && "opacity-50",
      )}
    >
      {icon}
      <View className="flex-1">
        <Text className={cn("text-base", isDanger && "text-danger")}>
          {label}
        </Text>
        {detail ? (
          <Text className="text-sm text-zinc-400">{detail}</Text>
        ) : null}
      </View>
      {trailing}
      {pushes ? (
        <ChevronRight width={16} height={16} className="text-zinc-500" />
      ) : null}
    </Pressable>
  );
}
