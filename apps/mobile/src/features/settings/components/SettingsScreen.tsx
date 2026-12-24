import type { ReactNode } from "react";
import { ScrollView, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { Text } from "@/components/card-kit/elements";
import { BackButton } from "@/ui/BackButton";
import { FloatingHeader, useHeaderSpace } from "@/ui/FloatingHeader";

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
  const headerSpace = useHeaderSpace();
  return (
    <View testID={testID} className="flex-1 bg-[#111111]">
      <ScrollView
        automaticallyAdjustKeyboardInsets
        keyboardShouldPersistTaps="handled"
        keyboardDismissMode="on-drag"
        contentContainerStyle={{
          paddingHorizontal: 16,
          paddingTop: headerSpace,
          paddingBottom: insets.bottom + 32,
          gap: 24,
        }}
      >
        {children}
      </ScrollView>
      <FloatingHeader>
        <BackButton testID="settings-back" />
        <Text className="flex-1 text-center text-base font-semibold">
          {title}
        </Text>
        <View className="size-11" />
      </FloatingHeader>
    </View>
  );
}
