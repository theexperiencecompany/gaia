import { Text } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { useSessionStore } from "@/lib/session";
import { TEST_ORIGIN, useIsTestPerson } from "@/lib/test-server";
import { fonts, themedStyles } from "@/ui/theme";

const HEIGHT = 13;

/** Says on every screen of GAIA Dev whose server it is on, in the strip under the status bar. */
export function ServerMark() {
  const styles = useStyles();
  const { top } = useSafeAreaInsets();
  const isSignedIn = useSessionStore(({ status }) => status === "signedIn");
  const isTest = useIsTestPerson();
  if (!TEST_ORIGIN || !isSignedIn) return null;
  return (
    <Text
      testID="server-mark"
      pointerEvents="none"
      allowFontScaling={false}
      style={[
        styles.mark,
        isTest ? styles.test : styles.live,
        { top: Math.max(0, top - HEIGHT) },
      ]}
    >
      {isTest ? "TEST SERVER" : "LIVE GAIA, YOUR REAL ACCOUNT"}
    </Text>
  );
}

const useStyles = themedStyles((colors) => ({
  mark: {
    position: "absolute",
    left: 0,
    right: 0,
    height: HEIGHT,
    textAlign: "center",
    fontFamily: fonts.bold,
    fontSize: 10,
    lineHeight: HEIGHT,
    letterSpacing: 0.6,
  },
  test: { color: colors.warningText },
  live: { color: colors.successText },
}));
