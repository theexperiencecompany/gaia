import { StyleSheet, Text, View } from "react-native";
import { Tick02Icon } from "@/components/icons";
import { colors, fonts } from "@/ui/theme";

/** What Pro includes, in the server's own words. */
export function PlanFeatures({ features }: { features: readonly string[] }) {
  return (
    <View style={styles.features}>
      {features.map((feature) => (
        <View key={feature} style={styles.feature}>
          <Tick02Icon width={20} height={20} color={colors.accent} />
          <Text style={styles.featureText}>{feature}</Text>
        </View>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  features: { gap: 14 },
  feature: { flexDirection: "row", gap: 12 },
  featureText: {
    flex: 1,
    color: colors.text,
    fontFamily: fonts.regular,
    fontSize: 16,
    lineHeight: 21,
  },
});
