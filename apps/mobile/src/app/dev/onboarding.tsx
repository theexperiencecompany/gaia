import { QueryClientProvider } from "@tanstack/react-query";
import { Redirect, useLocalSearchParams, useRouter } from "expo-router";
import { useEffect, useMemo, useState } from "react";
import { Pressable, ScrollView, StyleSheet, Text, View } from "react-native";
import {
  SafeAreaInsetsContext,
  useSafeAreaInsets,
} from "react-native-safe-area-context";
import { SafeAreaView } from "@/components/safe-area-view";
import { answering } from "@/features/billing/dev/preview-client";
import { PLAN_STATES } from "@/features/billing/dev/states";
import { OnboardingFlow } from "@/features/onboarding/components/OnboardingFlow";
import { FrameMeter } from "@/features/onboarding/dev/FrameMeter";
import {
  ONBOARDING_PREVIEWS,
  type OnboardingPreview,
} from "@/features/onboarding/dev/onboarding-previews";
import { useFakePorts } from "@/features/onboarding/dev/useFakePorts";
import {
  type CueHandler,
  type CueName,
  type Rehearsal,
  RehearsalContext,
} from "@/features/onboarding/rehearsal";
import { colors, fonts } from "@/ui/theme";

/** Lets the screen finish arriving before anything asks for the keyboard. */
const ARRIVE_MS = 600;

function useRehearsal({
  slowness = 1,
  isStill = false,
  moves,
}: OnboardingPreview) {
  const [listeners] = useState(() => new Map<CueName, Set<CueHandler>>());
  useEffect(() => {
    const timers = (moves ?? []).map(([at, cue, value = ""]) =>
      setTimeout(() => {
        for (const handle of listeners.get(cue) ?? []) handle(value);
      }, at * 1000),
    );
    return () => timers.forEach(clearTimeout);
  }, [moves, listeners]);
  const [rehearsal] = useState<Rehearsal>(() => ({
    slowness,
    isStill,
    listen: (cue, handler) => {
      const handlers = listeners.get(cue) ?? new Set();
      listeners.set(cue, handlers.add(handler));
      return () => handlers.delete(handler);
    },
  }));
  return rehearsal;
}

interface PreviewProps {
  preview: OnboardingPreview;
  onLeave: () => void;
}

function Preview({ preview, onLeave }: PreviewProps) {
  const rehearsal = useRehearsal(preview);
  const ports = useFakePorts(preview, onLeave);
  const { left, right } = useSafeAreaInsets();
  // An iPhone with a home button.
  const insets = useMemo(
    () => ({ top: 20, bottom: 0, left, right }),
    [left, right],
  );
  const [selling] = useState(() => answering(PLAN_STATES.offer));
  const flow = (
    <RehearsalContext.Provider value={rehearsal}>
      <OnboardingFlow ports={ports} />
    </RehearsalContext.Provider>
  );
  if (preview.sells)
    return <QueryClientProvider client={selling}>{flow}</QueryClientProvider>;
  if (!preview.height) return flow;
  return (
    <View style={styles.shorter}>
      <SafeAreaInsetsContext.Provider value={insets}>
        <View style={{ height: preview.height }}>{flow}</View>
      </SafeAreaInsetsContext.Provider>
    </View>
  );
}

function ArrivedPreview(props: PreviewProps) {
  const [hasArrived, setHasArrived] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setHasArrived(true), ARRIVE_MS);
    return () => clearTimeout(timer);
  }, []);
  return hasArrived ? <Preview {...props} /> : null;
}

/**
 * Every onboarding screen on made-up data, with no server and no account.
 * `?screen=` opens one, and `&frames=1` counts its frames; without it, the list. Sign out in its menu leaves a preview.
 */
export default function OnboardingPreviews() {
  const router = useRouter();
  const { screen, frames } = useLocalSearchParams<{
    screen?: string;
    frames?: string;
  }>();
  if (!__DEV__) return <Redirect href="/" />;
  const preview = ONBOARDING_PREVIEWS.find(({ id }) => id === screen);
  if (preview)
    return (
      <>
        <ArrivedPreview
          key={preview.id}
          preview={preview}
          onLeave={() => router.replace("/dev/onboarding")}
        />
        {frames ? <FrameMeter /> : null}
      </>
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
  shorter: { flex: 1, justifyContent: "flex-end", backgroundColor: "#3f3f46" },
  list: { padding: 16, gap: 8 },
  row: { padding: 14, borderRadius: 14, backgroundColor: colors.surface },
  title: { color: colors.text, fontFamily: fonts.medium, fontSize: 16 },
  id: { color: colors.textMuted, fontFamily: fonts.mono, fontSize: 13 },
});
