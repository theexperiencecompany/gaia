import { ChevronRight } from "@gaia/shared/cards/brand-icons";
import { useRouter } from "expo-router";
import { Pressable, StyleSheet, Text, View } from "react-native";
import { useIntegrations } from "@/components/card-kit/app";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { haptics } from "@/ui/haptics";
import { colors, fonts } from "@/ui/theme";

const ICONS = 6;

/** Web's "Connect your tools" banner, as the composer's own first row in a chat not started yet. */
export function ConnectToolsStrip() {
  const router = useRouter();
  const { integrations } = useIntegrations();
  const unconnected = integrations.filter(
    ({ status }) => status !== "connected",
  );
  if (unconnected.length === 0) return null;
  const more = unconnected.length - ICONS;
  return (
    <Pressable
      testID="connect-tools"
      accessibilityRole="button"
      accessibilityLabel="Connect your tools to GAIA"
      style={({ pressed }) => [styles.row, pressed && styles.pressed]}
      onPress={() => {
        haptics.tap();
        router.push("/settings/connected-apps");
      }}
    >
      <Text style={styles.label}>Connect your tools</Text>
      <View style={styles.icons}>
        {unconnected.slice(0, ICONS).map(({ id, iconUrl, category }) => (
          <IntegrationIcon
            key={id}
            integrationId={id}
            iconUrl={iconUrl}
            category={category}
            size={15}
          />
        ))}
        {more > 0 && <Text style={styles.label}>{`+${more}`}</Text>}
      </View>
      <ChevronRight width={14} height={14} color={colors.textMuted} />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  row: {
    height: 40,
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    marginHorizontal: 18,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: colors.hairline,
  },
  pressed: { opacity: 0.6 },
  label: {
    color: colors.textSecondary,
    fontFamily: fonts.medium,
    fontSize: 12,
  },
  icons: {
    flex: 1,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "flex-end",
    gap: 6,
  },
});
