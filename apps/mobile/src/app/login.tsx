import { Redirect, useRouter } from "expo-router";
import { useEffect, useState } from "react";
import { Pressable, StyleSheet, Text } from "react-native";
import type { LoginProvider } from "@/features/auth/auth-api";
import { signInWithProvider } from "@/features/auth/auth-store";
import { SignInActions } from "@/features/auth/components/SignInActions";
import { FirstLaunch } from "@/features/first-launch/FirstLaunch";
import {
  markOpened,
  wasOpenedBefore,
} from "@/features/first-launch/lib/first-open";
import { playTouch } from "@/features/first-launch/lib/sound";
import { useSessionStore } from "@/lib/session";
import { hideSplash } from "@/lib/splash";
import { TEST_ORIGIN } from "@/lib/test-server";
import { AlwaysDark } from "@/ui/AlwaysDark";
import { haptics } from "@/ui/haptics";
import { fonts } from "@/ui/theme";

/** The screen before this one has faded out by then. */
const ARRIVES_MS = 260;
const DONE_VOLUME = 0.35;

/** The small door to the test people, for GAIA Dev alone. */
function TestPeopleLink({ onPress }: { onPress: () => void }) {
  return (
    <Pressable
      testID="test-people-link"
      accessibilityRole="button"
      hitSlop={8}
      onPress={onPress}
    >
      <Text style={styles.link}>Test people</Text>
    </Pressable>
  );
}

function LoginScreen() {
  const router = useRouter();
  const status = useSessionStore((state) => state.status);
  const [isFirst] = useState(() => !wasOpenedBefore());
  const [isWaiting, setIsWaiting] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => hideSplash(isFirst), ARRIVES_MS);
    return () => clearTimeout(timer);
  }, [isFirst]);

  if (status === "signedIn") return <Redirect href="/" />;

  const signIn = async (provider: LoginProvider) => {
    const session = await signInWithProvider(provider);
    if (!session) return;
    haptics.success();
    playTouch("done", 0, DONE_VOLUME);
    router.replace("/");
  };

  return (
    <FirstLaunch
      isFirst={isFirst}
      isWaiting={isWaiting}
      onBegin={markOpened}
      corner={
        TEST_ORIGIN ? (
          <TestPeopleLink onPress={() => router.push("/dev/people")} />
        ) : null
      }
    >
      <SignInActions
        signIn={signIn}
        onScan={() => router.push("/auth/scan")}
        onBusy={setIsWaiting}
      />
    </FirstLaunch>
  );
}

/** The signed-out screen: GAIA, and the ways in. */
export default function LoginRoute() {
  return (
    <AlwaysDark>
      <LoginScreen />
    </AlwaysDark>
  );
}

const styles = StyleSheet.create({
  link: {
    color: "rgba(255,255,255,0.5)",
    fontFamily: fonts.regular,
    fontSize: 12,
  },
});
