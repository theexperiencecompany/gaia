import type { ErrorBoundaryProps } from "expo-router";
import { useEffect, useState } from "react";
import { View } from "react-native";
import { lastSeenMascot } from "@/features/mascot/last-seen";
import { Note } from "@/features/mascot/notes/GaiaNote";
import { NOTES } from "@/features/mascot/notes/notes";
import { themedStyles } from "@/ui/theme";

/** Instead of a screen that broke. It asks nothing of the app, which may be what broke. */
export function CrashScreen({ error, retry }: ErrorBoundaryProps) {
  const styles = useStyles();
  const [look] = useState(lastSeenMascot);
  useEffect(() => {
    console.error("[app] a screen broke:", error);
  }, [error]);
  return (
    <View style={styles.root}>
      <Note
        testID="crash-screen"
        look={look}
        isAlive={false}
        {...NOTES.broke}
        action={{ label: "Try again", onPress: () => void retry() }}
      />
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  root: { flex: 1, justifyContent: "center", backgroundColor: colors.bg },
}));
