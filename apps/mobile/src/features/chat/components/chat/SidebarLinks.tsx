import { useRouter } from "expo-router";
import { Pressable, Text } from "react-native";
import { ConnectIcon } from "@/components/icons";
import { fonts, themedStyles, useColors } from "@/ui/theme";

/** The places in GAIA beside the chats, as at the top of web's sidebar. */
export function SidebarLinks() {
  const router = useRouter();
  const colors = useColors();
  const styles = useStyles();
  return (
    <Pressable
      testID="sidebar-integrations"
      accessibilityRole="button"
      onPress={() => router.push("/integrations")}
      style={({ pressed }) => [styles.row, pressed && styles.pressed]}
    >
      <ConnectIcon size={20} color={colors.textSecondary} />
      <Text style={styles.label}>Integrations</Text>
    </Pressable>
  );
}

const useStyles = themedStyles((colors) => ({
  row: {
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
    minHeight: 44,
    marginHorizontal: 8,
    paddingHorizontal: 12,
    borderRadius: 14,
  },
  pressed: { backgroundColor: colors.surface },
  label: { color: colors.text, fontFamily: fonts.medium, fontSize: 16 },
}));
