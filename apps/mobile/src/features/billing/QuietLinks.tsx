import { Pressable, Text, View } from "react-native";
import { haptics } from "@/ui/haptics";
import { fonts, themedStyles } from "@/ui/theme";

interface QuietLinksProps {
  links: readonly { label: string; onPress: () => void }[];
}

/** Other ways on, said quietly under GAIA's words. */
export function QuietLinks({ links }: QuietLinksProps) {
  const styles = useStyles();
  return (
    <View style={styles.links}>
      {links.map(({ label, onPress }) => (
        <Pressable
          key={label}
          accessibilityRole="link"
          onPress={() => {
            haptics.tap();
            onPress();
          }}
          style={({ pressed }) => [styles.link, pressed && styles.pressed]}
        >
          <Text style={styles.label}>{label}</Text>
        </Pressable>
      ))}
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  links: {
    flexDirection: "row",
    flexWrap: "wrap",
    columnGap: 20,
    paddingHorizontal: 32,
    paddingTop: 4,
  },
  link: { minHeight: 44, justifyContent: "center" },
  pressed: { opacity: 0.6 },
  label: {
    color: colors.textSecondary,
    fontFamily: fonts.medium,
    fontSize: 15,
  },
}));
