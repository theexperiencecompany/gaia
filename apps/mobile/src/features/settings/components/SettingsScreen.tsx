import type { ReactNode } from "react";
import { ScrollView, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { Text } from "@/components/card-kit/elements";
import { BackButton } from "@/ui/BackButton";

interface SettingsScreenProps {
  title: string;
  testID?: string;
  children: ReactNode;
}

export function SettingsScreen({
  title,
  testID,
  children,
}: SettingsScreenProps) {
  const insets = useSafeAreaInsets();
  return (
    <View
      testID={testID}
      className="flex-1 bg-[#111111]"
      style={{ paddingTop: insets.top }}
    >
      <View className="h-14 flex-row items-center px-3">
        <BackButton testID="settings-back" />
        <Text className="flex-1 text-center text-base font-semibold">
          {title}
        </Text>
        <View className="size-11" />
      </View>
      <ScrollView
        automaticallyAdjustKeyboardInsets
        keyboardShouldPersistTaps="handled"
        keyboardDismissMode="on-drag"
        contentContainerStyle={{
          padding: 16,
          paddingBottom: insets.bottom + 32,
          gap: 24,
        }}
      >
        {children}
      </ScrollView>
    </View>
  );
}
