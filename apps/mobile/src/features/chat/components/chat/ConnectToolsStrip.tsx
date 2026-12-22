import { ChevronRight } from "@gaia/shared/cards/brand-icons";
import { useRouter } from "expo-router";
import { Pressable, StyleSheet, Text, View } from "react-native";
import { useIntegrations } from "@/components/card-kit/app";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { GlassSurface } from "@/ui/glass";
import { haptics } from "@/ui/haptics";
import { colors, fonts } from "@/ui/theme";

const ICONS = 4;
// Rounder than web's 82: the taller the pill, the longer its shoulders where it shows over the composer.
const PILL = 124;
const RISE = 38;

/** Web's "Connect your tools" arch: a pill a little narrower than the composer, rising from behind it. */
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
      style={styles.root}
      onPress={() => {
        haptics.tap();
        router.push("/settings/connected-apps");
      }}
    >
      <GlassSurface
        interactive
        style={styles.pill}
        fallbackColor="rgba(39,39,42,0.9)"
      >
        <View style={styles.row}>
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
        </View>
      </GlassSurface>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  root: { width: "88%", alignSelf: "center", marginBottom: RISE - PILL },
  pill: { height: PILL, borderRadius: PILL / 2 },
  row: {
    height: RISE,
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    paddingHorizontal: 36,
  },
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
