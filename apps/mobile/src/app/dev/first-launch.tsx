import { Redirect, useLocalSearchParams } from "expo-router";
import { useState } from "react";
import { Pressable, StyleSheet, Text, View } from "react-native";
import {
  SafeAreaFrameContext,
  SafeAreaInsetsContext,
  useSafeAreaFrame,
} from "react-native-safe-area-context";
import { SignInActions } from "@/features/auth/components/SignInActions";
import { FirstLaunch } from "@/features/first-launch/FirstLaunch";
import { FrameMeter } from "@/features/onboarding/dev/FrameMeter";
import { DEV_SCREENS } from "@/lib/constants";
import { AlwaysDark } from "@/ui/AlwaysDark";
import { fonts, useColors } from "@/ui/theme";

/** An iPhone with a home button. */
const SMALL = {
  frame: { width: 375, height: 667 },
  insets: { top: 20, bottom: 0, left: 0, right: 0 },
};
/** As long as going to Apple and back. */
const AWAY_MS = 3000;

const goAndComeBack = () =>
  new Promise<void>((resolve) => setTimeout(resolve, AWAY_MS));

/**
 * The first launch, as often as anyone likes and signing nobody in. `?return=1` is every later
 * visit, `&at=` a second to start at, `&slow=4` four times slower and silent, `&still=1` Reduce
 * Motion, `&night=1` the room that stays navy, `&small=1` an iPhone SE and `&frames=1` counts its frames.
 */
export default function FirstLaunchPreview() {
  const { at, slow, still, small, frames, night, ...rest } =
    useLocalSearchParams<Record<string, string>>();
  const [round, setRound] = useState(0);
  const [isWaiting, setIsWaiting] = useState(false);
  const [isNight, setIsNight] = useState(night === "1");
  // The page the app opens on after it, whatever this screen itself is.
  const page = useColors().bg;
  const frame = useSafeAreaFrame();
  if (!DEV_SCREENS) return <Redirect href="/" />;

  const screen = (
    <FirstLaunch
      key={round}
      isFirst={round > 0 || rest.return !== "1"}
      isWaiting={isWaiting}
      page={isNight ? null : page}
      rehearsal={{
        at: round > 0 ? 0 : Number(at ?? 0),
        slowness: Number(slow ?? 1),
        isStill: still === "1",
      }}
      corner={
        <View style={styles.corner}>
          <Pressable
            accessibilityRole="button"
            hitSlop={8}
            onPress={() => setRound(round + 1)}
          >
            <Text style={styles.again}>Play again</Text>
          </Pressable>
          <Pressable
            accessibilityRole="button"
            hitSlop={8}
            onPress={() => {
              setIsNight(!isNight);
              setRound(round + 1);
            }}
          >
            <Text style={styles.again}>{isNight ? "Matched" : "Navy"}</Text>
          </Pressable>
        </View>
      }
    >
      <SignInActions
        signIn={goAndComeBack}
        onScan={() => undefined}
        onBusy={setIsWaiting}
      />
    </FirstLaunch>
  );
  const meter = frames ? <FrameMeter key={`frames-${round}`} /> : null;
  if (small !== "1")
    return (
      <AlwaysDark>
        {screen}
        {meter}
      </AlwaysDark>
    );
  return (
    <AlwaysDark>
      <View style={styles.around}>
        <SafeAreaInsetsContext.Provider value={SMALL.insets}>
          <SafeAreaFrameContext.Provider value={{ ...frame, ...SMALL.frame }}>
            <View style={[styles.small, SMALL.frame]}>{screen}</View>
          </SafeAreaFrameContext.Provider>
        </SafeAreaInsetsContext.Provider>
        {meter}
      </View>
    </AlwaysDark>
  );
}

const styles = StyleSheet.create({
  around: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: "#3f3f46",
  },
  small: { overflow: "hidden" },
  corner: { flexDirection: "row", gap: 8 },
  again: {
    paddingHorizontal: 16,
    paddingVertical: 8,
    borderRadius: 17,
    overflow: "hidden",
    backgroundColor: "#29b6ff",
    color: "#071a35",
    fontFamily: fonts.semibold,
    fontSize: 15,
  },
});
