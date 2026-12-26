import { useRouter } from "expo-router";
import type { ReactNode } from "react";
import { ActivityIndicator, StyleSheet, View } from "react-native";
import { Cancel01Icon } from "@/components/icons";
import { SafeAreaView } from "@/components/safe-area-view";
import { GaiaNote } from "@/features/mascot/notes/GaiaNote";
import { NOTES } from "@/features/mascot/notes/notes";
import { GlassIconButton } from "@/ui/GlassIconButton";
import { Text } from "./card-kit/elements";

interface ViewerScreenProps {
  title: string;
  /** Given when the content could not be shown. */
  onRetry?: () => void;
  children: ReactNode;
}

/** Covers a viewer until its content arrives. */
export function ViewerLoading() {
  return (
    <View
      style={StyleSheet.absoluteFill}
      className="items-center justify-center bg-panel"
    >
      <ActivityIndicator accessibilityLabel="Loading" />
    </View>
  );
}

/** A full-screen page for one thing opened from the chat. */
export function ViewerScreen({ title, onRetry, children }: ViewerScreenProps) {
  const router = useRouter();
  return (
    <SafeAreaView className="flex-1 bg-panel" edges={["top"]}>
      <View className="flex-row items-center gap-3 px-4 py-2">
        <View className="flex-1">
          <Text className="truncate font-semibold">{title}</Text>
        </View>
        <GlassIconButton
          icon={Cancel01Icon}
          iconSize={18}
          accessibilityLabel="Close"
          // Opened straight from a link, there is nothing to go back to.
          onPress={() =>
            router.canGoBack() ? router.back() : router.replace("/")
          }
        />
      </View>
      {onRetry ? (
        <View className="flex-1 justify-center">
          <GaiaNote
            testID="viewer-failed"
            {...NOTES.failed}
            action={{ label: "Try again", onPress: onRetry }}
          />
        </View>
      ) : (
        <View className="flex-1">{children}</View>
      )}
    </SafeAreaView>
  );
}
