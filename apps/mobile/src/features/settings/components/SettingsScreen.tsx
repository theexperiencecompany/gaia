import { ChevronLeft } from "@gaia/shared/cards/brand-icons";
import { useRouter } from "expo-router";
import type { ReactNode } from "react";
import { Pressable, ScrollView, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { Text } from "@/components/card-kit/elements";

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
  const router = useRouter();
  const insets = useSafeAreaInsets();
  return (
    <View
      testID={testID}
      className="flex-1 bg-[#111111]"
      style={{ paddingTop: insets.top }}
    >
      <View className="h-14 flex-row items-center px-3">
        <Pressable
          accessibilityRole="button"
          accessibilityLabel="Back"
          testID="settings-back"
          onPress={() => router.back()}
          hitSlop={8}
          className="size-10 items-center justify-center rounded-full bg-zinc-800/60 active:opacity-70"
        >
          <ChevronLeft width={22} height={22} className="text-zinc-100" />
        </Pressable>
        <Text className="flex-1 text-center text-base font-semibold">
          {title}
        </Text>
        <View className="size-10" />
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
