import { ChevronRight } from "@gaia/shared/cards/brand-icons";
import { useRouter } from "expo-router";
import { Pressable, StyleSheet, Text, View } from "react-native";
import { useIntegrations } from "@/components/card-kit/app";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { GlassSurface } from "@/ui/glass";
import { haptics } from "@/ui/haptics";
import { colors, fonts } from "@/ui/theme";

/** How far it rises over the composer; the rest runs on behind it. */
const RISE = 36;
const HEIGHT = 82;
const ICONS = 6;

/** Web's "Connect your tools" arch over the composer of a chat not started yet. */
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
      <GlassSurface glassStyle="clear" interactive style={styles.arch}>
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
  root: { position: "absolute", top: -RISE, left: "4%", right: "4%" },
  arch: { height: HEIGHT, borderRadius: HEIGHT / 2, overflow: "hidden" },
  row: {
    height: RISE,
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    paddingLeft: 26,
    paddingRight: 22,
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
