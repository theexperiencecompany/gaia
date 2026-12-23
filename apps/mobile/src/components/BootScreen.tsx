import { Image } from "expo-image";
import { ActivityIndicator, View } from "react-native";
import { themedStyles, useColors } from "@/ui/theme";

/** Splash-adjacent canvas shown while the saved session is being restored. */
export function BootScreen() {
  const colors = useColors();
  const styles = useStyles();
  return (
    <View style={styles.root} testID="boot-screen">
      <Image
        source={require("@/assets/icons/gaialogo-mark.png")}
        style={styles.logo}
        contentFit="contain"
      />
      <ActivityIndicator color={colors.text} />
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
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
}));
