import { Image } from "expo-image";
import { ActivityIndicator, StyleSheet, View } from "react-native";
import { AuroraBackground } from "@/ui/background";
import { colors } from "@/ui/theme";

/** Splash-adjacent canvas shown while the saved session is being restored. */
export function BootScreen() {
  return (
    <View style={styles.root} testID="boot-screen">
      <AuroraBackground />
      <Image
        source={require("@/assets/icons/gaialogo-mark.png")}
        style={styles.logo}
        contentFit="contain"
      />
      <ActivityIndicator color={colors.textMuted} />
    </View>
  );
}

const styles = StyleSheet.create({
  root: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
    gap: 24,
    backgroundColor: colors.bg,
  },
  logo: {
    width: 76,
    height: 76,
  },
});
