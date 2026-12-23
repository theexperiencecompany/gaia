import { Redirect, useLocalSearchParams, useRouter } from "expo-router";
import { Pressable, ScrollView, StyleSheet, Text } from "react-native";
import { SafeAreaView } from "@/components/safe-area-view";
import { OnboardingFlow } from "@/features/onboarding/components/OnboardingFlow";
import {
  ONBOARDING_PREVIEWS,
  type OnboardingPreview,
} from "@/features/onboarding/dev/onboarding-previews";
import { useFakePorts } from "@/features/onboarding/dev/useFakePorts";
import { RehearsalContext } from "@/features/onboarding/motion";
import { colors, fonts } from "@/ui/theme";

function Preview({
  preview,
  onLeave,
}: {
  preview: OnboardingPreview;
  onLeave: () => void;
}) {
  const { slowness = 1, pick } = preview;
  return (
    <RehearsalContext.Provider value={{ slowness, pick }}>
      <OnboardingFlow ports={useFakePorts(preview, onLeave)} />
    </RehearsalContext.Provider>
  );
}

/**
 * Every onboarding screen on made-up data, with no server and no account.
 * `?screen=` opens one; without it, the list. The account button leaves a preview.
 */
export default function OnboardingPreviews() {
  const router = useRouter();
  const { screen } = useLocalSearchParams<{ screen?: string }>();
  if (!__DEV__) return <Redirect href="/" />;
  const preview = ONBOARDING_PREVIEWS.find(({ id }) => id === screen);
  if (preview)
    return (
      <Preview
        key={preview.id}
        preview={preview}
        onLeave={() => router.replace("/dev/onboarding")}
      />
    );
  return (
    <SafeAreaView className="flex-1 bg-[#111111]">
      <ScrollView contentContainerStyle={styles.list}>
        {ONBOARDING_PREVIEWS.map(({ id, title }) => (
          <Pressable
            key={id}
            accessibilityRole="link"
            onPress={() => router.replace(`/dev/onboarding?screen=${id}`)}
            style={styles.row}
          >
            <Text style={styles.title}>{title}</Text>
            <Text style={styles.id}>{id}</Text>
          </Pressable>
        ))}
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  list: { padding: 16, gap: 8 },
  row: { padding: 14, borderRadius: 14, backgroundColor: colors.surface },
  title: { color: colors.text, fontFamily: fonts.medium, fontSize: 16 },
  id: { color: colors.textMuted, fontFamily: fonts.mono, fontSize: 13 },
});
