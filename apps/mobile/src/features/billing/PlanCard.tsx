import type { PlanDuration } from "@gaia/shared/api/generated";
import { Pressable, Text, View } from "react-native";
import { Tick02Icon } from "@/components/icons";
import { haptics } from "@/ui/haptics";
import { fonts, radii, themedStyles, useColors } from "@/ui/theme";
import type { PlanOption } from "./usePlanOptions";

export const CYCLES: Record<PlanDuration, { label: string; period: string }> = {
  monthly: { label: "Monthly", period: "month" },
  yearly: { label: "Yearly", period: "year" },
};

interface PlanCardProps {
  option: PlanOption;
  isChosen: boolean;
  onChoose: () => void;
}

/** One way to pay, picked by tapping anywhere on it. */
export function PlanCard({ option, isChosen, onChoose }: PlanCardProps) {
  const colors = useColors();
  const styles = useStyles();
  const { cycle, price, monthly, saving } = option;
  const { label, period } = CYCLES[cycle];
  return (
    <Pressable
      testID={`plan-${cycle}`}
      accessibilityRole="radio"
      accessibilityState={{ checked: isChosen }}
      onPress={() => {
        haptics.selection();
        onChoose();
      }}
      style={({ pressed }) => [
        styles.card,
        isChosen && styles.chosen,
        pressed && styles.pressed,
      ]}
    >
      <View style={[styles.mark, isChosen && styles.markChosen]}>
        {isChosen ? (
          <Tick02Icon width={16} height={16} color={colors.onAccent} />
        ) : null}
      </View>
      <View style={styles.words}>
        <View style={styles.line}>
          <Text style={styles.label}>{label}</Text>
          {saving === null ? null : (
            <Text style={styles.saving}>{`Save ${saving}%`}</Text>
          )}
        </View>
        <Text style={styles.price}>{`${price} a ${period}`}</Text>
        {monthly ? (
          <Text style={styles.detail}>{`Works out to ${monthly} a month`}</Text>
        ) : null}
      </View>
    </Pressable>
  );
}

/** Where the plans will be, while the store is asked for their prices. */
export function PlanCardPlaceholder() {
  const styles = useStyles();
  return (
    <View
      style={styles.card}
      accessible
      accessibilityLabel="Loading plans"
      className="animate-pulse"
    >
      <View style={styles.mark} />
      <View style={styles.words}>
        <View style={[styles.bar, { width: 88 }]} />
        <View style={[styles.bar, { width: 140 }]} />
      </View>
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  card: {
    flexDirection: "row",
    alignItems: "center",
    gap: 14,
    minHeight: 84,
    paddingHorizontal: 18,
    paddingVertical: 16,
    borderRadius: radii.xl,
    borderCurve: "continuous",
    borderWidth: 1.5,
    borderColor: colors.hairline,
    backgroundColor: colors.surface,
  },
  chosen: { borderColor: colors.accent, backgroundColor: colors.accentWash },
  pressed: { opacity: 0.8 },
  mark: {
    width: 24,
    height: 24,
    borderRadius: 12,
    alignItems: "center",
    justifyContent: "center",
    borderWidth: 1.5,
    borderColor: colors.hairlineStrong,
  },
  markChosen: { borderColor: colors.accent, backgroundColor: colors.accent },
  words: { flex: 1, gap: 4 },
  line: { flexDirection: "row", flexWrap: "wrap", columnGap: 10 },
  label: { color: colors.text, fontFamily: fonts.semibold, fontSize: 17 },
  saving: {
    color: colors.accentText,
    fontFamily: fonts.semibold,
    fontSize: 15,
  },
  price: {
    color: colors.text,
    fontFamily: fonts.regular,
    fontSize: 16,
    fontVariant: ["tabular-nums"],
  },
  detail: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 14,
  },
  bar: {
    height: 14,
    borderRadius: 7,
    backgroundColor: colors.surfaceStrong,
  },
}));
