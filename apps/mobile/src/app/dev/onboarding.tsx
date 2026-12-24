import { isKnownNeed } from "@gaia/shared/onboarding/questions";
import { QueryClientProvider } from "@tanstack/react-query";
import { Redirect, useLocalSearchParams, useRouter } from "expo-router";
import { useEffect, useState } from "react";
import { FlatList, Pressable, StyleSheet, Text, View } from "react-native";
import {
  SafeAreaFrameContext,
  SafeAreaInsetsContext,
  useSafeAreaFrame,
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
import { WORDS } from "@/features/onboarding/words";
import { DEV_SCREENS } from "@/lib/constants";
import { colors, fonts } from "@/ui/theme";

/** Lets the screen finish arriving before anything asks for the keyboard. */
const ARRIVE_MS = 600;
/** An iPhone with a home button, held upright. */
const SHORT_PHONE_WIDTH = 375;
const SHORT_PHONE_INSETS = { top: 20, bottom: 0, left: 0, right: 0 };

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
  const frame = useSafeAreaFrame();
  const [selling] = useState(() => answering(PLAN_STATES.offer));
  const flow = (
    <RehearsalContext.Provider value={rehearsal}>
      <OnboardingFlow ports={ports} startsDressing={preview.isDressing} />
    </RehearsalContext.Provider>
  );
  if (preview.sells)
    return <QueryClientProvider client={selling}>{flow}</QueryClientProvider>;
  if (!preview.height) return flow;
  return (
    <View style={styles.shorter}>
      <SafeAreaInsetsContext.Provider value={SHORT_PHONE_INSETS}>
        <SafeAreaFrameContext.Provider
          value={{
            ...frame,
            width: SHORT_PHONE_WIDTH,
            height: preview.height,
          }}
        >
          <View style={{ width: SHORT_PHONE_WIDTH, height: preview.height }}>
            {flow}
          </View>
        </SafeAreaFrameContext.Provider>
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

/** The preview for someone who picked this first; anything unknown is a job in their own words. */
const withNeed = (
  preview: OnboardingPreview,
  need: string,
): OnboardingPreview => ({
  ...preview,
  draft: {
    ...preview.draft,
    ...(isKnownNeed(need)
      ? { selectedNeeds: [need] }
      : { selectedNeeds: [], otherNeed: "Walking the dog" }),
  },
});

/** Each headline of the plans, by the need it answers. */
const HEADLINES = [
  ...Object.entries(WORDS.paywall.headlines),
  ["own", WORDS.paywall.anyHeadline],
].map(([need, title]) => ({ id: `plan&need=${need}`, title }));

/**
 * Every onboarding screen on made-up data, with no server and no account.
 * `?step=` opens one, `&need=` has them pick that need first, and `&frames=1` counts its frames; without it, the list. Sign out in its menu leaves a preview.
 */
export default function OnboardingPreviews() {
  const router = useRouter();
  const { step, need, frames } = useLocalSearchParams<{
    step?: string;
    need?: string;
    frames?: string;
  }>();
  if (!DEV_SCREENS) return <Redirect href="/" />;
  const preview = ONBOARDING_PREVIEWS.find(({ id }) => id === step);
  if (preview)
    return (
      <>
        <ArrivedPreview
          key={`${preview.id} ${need}`}
          preview={need ? withNeed(preview, need) : preview}
          onLeave={() => router.replace("/dev/chat?state=first")}
        />
        {frames ? <FrameMeter /> : null}
      </>
    );
  return (
    <SafeAreaView className="flex-1 bg-[#111111]">
      <FlatList
        contentContainerStyle={styles.list}
        data={[...ONBOARDING_PREVIEWS, ...HEADLINES]}
        keyExtractor={({ id }) => id}
        renderItem={({ item: { id, title } }) => (
          <Pressable
            accessibilityRole="link"
            onPress={() => router.replace(`/dev/onboarding?step=${id}`)}
            style={styles.row}
          >
            <Text style={styles.title}>{title}</Text>
            <Text style={styles.id}>{id}</Text>
          </Pressable>
        )}
      />
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  shorter: {
    flex: 1,
    alignItems: "center",
    justifyContent: "flex-end",
    backgroundColor: "#3f3f46",
  },
  list: { padding: 16, gap: 8 },
  row: { padding: 14, borderRadius: 14, backgroundColor: colors.surface },
  title: { color: colors.text, fontFamily: fonts.medium, fontSize: 16 },
  id: { color: colors.textMuted, fontFamily: fonts.mono, fontSize: 13 },
});
