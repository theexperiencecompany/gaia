import { Pressable, Text } from "react-native";
import { haptics } from "@/ui/haptics";
import { fonts, themedStyles } from "@/ui/theme";

interface QuietButtonProps {
  label: string;
  onPress: () => void;
  testID?: string;
}

/** The other way on, said quietly under the main button. */
export function QuietButton({ label, onPress, testID }: QuietButtonProps) {
  const styles = useStyles();
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      onPress={() => {
        haptics.tap();
        onPress();
      }}
      style={({ pressed }) => [styles.button, pressed && styles.pressed]}
    >
      <Text style={styles.label}>{label}</Text>
    </Pressable>
  );
}

const useStyles = themedStyles((colors) => ({
  button: { minHeight: 44, alignItems: "center", justifyContent: "center" },
  pressed: { opacity: 0.6 },
  label: {
    color: colors.textSecondary,
    fontFamily: fonts.medium,
    fontSize: 16,
  },
}));
