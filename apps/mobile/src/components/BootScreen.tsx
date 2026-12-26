import { useEffect, useState } from "react";
import { StyleSheet, View } from "react-native";
import { useSafeAreaFrame } from "react-native-safe-area-context";
import { MascotStill } from "@/features/mascot/components/MascotStill";
import { lastSeenMascot } from "@/features/mascot/last-seen";
import { leaveFrom } from "@/features/mascot/left-place";
import { themedStyles } from "@/ui/theme";

const BALL_PT = 132;

/** While the app finds out who is using it: their GAIA, in the middle, which then goes to its place in the chat. */
export function BootScreen() {
  const styles = useStyles();
  const { width, height } = useSafeAreaFrame();
  // A still: it is seen for a moment, and a living one would take that moment to start.
  const [look] = useState(lastSeenMascot);
  useEffect(
    () => leaveFrom({ x: width / 2, y: height / 2, size: BALL_PT }),
    [width, height],
  );
  return (
    <View
      style={styles.root}
      testID="boot-screen"
      accessibilityLabel="GAIA is starting"
    >
      <MascotStill look={look} size={BALL_PT} />
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  root: {
    ...StyleSheet.absoluteFill,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: colors.bg,
  },
}));
