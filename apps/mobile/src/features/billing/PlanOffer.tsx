import type { CheckoutSource, PlanDuration } from "@gaia/shared/api/generated";
import type { PurchasePhase } from "@gaia/shared/billing";
import { useState } from "react";
import { Linking, Text, View } from "react-native";
import { RaisedButton } from "@/components/card-kit/raised-button";
import { Tick02Icon } from "@/components/icons";
import { webUrl } from "@/lib/constants";
import { fonts, themedStyles, useColors } from "@/ui/theme";
import { OfferSheet, TITLE_GROWTH } from "./OfferSheet";
import { PlanCard, PlanCardPlaceholder } from "./PlanCard";
import { PurchaseProgress } from "./PurchaseProgress";
import { usePurchaseDesk, usePurchasePhase } from "./purchase-desk";
import { QuietLinks } from "./QuietLinks";
import { usePlan } from "./usePlan";
import { CYCLES, type PlanOption, usePlanOptions } from "./usePlanOptions";
import { useRestore } from "./useRestore";

const REASONS = {
  blocked:
    "Purchases are turned off on this iPhone. You can allow them in Screen Time.",
  store: "That payment didn't go through. You haven't been charged.",
  server: "We couldn't reach GAIA. You haven't been charged. Try again.",
  unsure:
    "We couldn't finish that purchase. If Apple charged you, GAIA Pro turns on by itself.",
} as const satisfies Record<
  Extract<PurchasePhase, { name: "failed" }>["reason"],
  string
>;

const visit = (path: string) => () => void Linking.openURL(webUrl(path));

interface PlanOfferProps {
  /** Where in the app this offer was asked for, for the purchase funnel. */
  source: CheckoutSource;
  onClose: () => void;
}

/** The two ways to pay for Pro, and everything that follows the tap on Subscribe. */
export function PlanOffer({ source, onClose }: PlanOfferProps) {
  const colors = useColors();
  const styles = useStyles();
  const { buy } = usePurchaseDesk();
  const phase = usePurchasePhase();
  const { status } = usePlan();
  const { options, features, isError, retry } = usePlanOptions();
  const { restore, isRestoring } = useRestore();
  const [cycle, setCycle] = useState<PlanDuration>("monthly");

  if (
    phase.name !== "idle" &&
    phase.name !== "opening" &&
    phase.name !== "failed"
  )
    return <PurchaseProgress phase={phase} onDone={onClose} />;

  const isBack = Boolean(status?.has_ever_subscribed);
  const chosen: PlanOption | undefined =
    options.find((option) => option.cycle === cycle) ?? options[0];

  const renderPlans = () => {
    if (chosen)
      return (
        <View style={styles.plans} accessibilityRole="radiogroup">
          {options.map((option) => (
            <PlanCard
              key={option.cycle}
              option={option}
              isChosen={option.cycle === chosen.cycle}
              onChoose={() => setCycle(option.cycle)}
            />
          ))}
        </View>
      );
    if (isError)
      return (
        <Text style={styles.body}>
          We couldn't load the plans. Check your connection and try again.
        </Text>
      );
    return (
      <View style={styles.plans}>
        <PlanCardPlaceholder />
        <PlanCardPlaceholder />
      </View>
    );
  };

  const renderFooter = () => {
    if (chosen)
      return (
        <View style={styles.footer}>
          {phase.name === "failed" ? (
            <Text style={styles.failure} accessibilityRole="alert">
              {REASONS[phase.reason]}
            </Text>
          ) : null}
          <RaisedButton
            isWide
            testID="plans-subscribe"
            label={`Subscribe for ${chosen.price} a ${CYCLES[chosen.cycle].period}`}
            isBusy={phase.name === "opening"}
            onPress={() => void buy(chosen.cycle, source)}
          />
        </View>
      );
    return isError ? (
      <RaisedButton
        isWide
        testID="plans-retry"
        label="Try again"
        onPress={retry}
      />
    ) : null;
  };

  return (
    <OfferSheet testID="plan-offer" onClose={onClose} footer={renderFooter()}>
      <View style={styles.page}>
        <View style={styles.words}>
          <Text
            style={styles.title}
            accessibilityRole="header"
            maxFontSizeMultiplier={TITLE_GROWTH}
          >
            {isBack ? "Welcome back" : "GAIA Pro"}
          </Text>
          <Text style={styles.body}>
            {isBack
              ? "Pick up right where you left off."
              : "Everything GAIA does, in one plan."}
          </Text>
        </View>

        {/* The choice comes first, so both plans are whole before anyone scrolls. */}
        <View style={styles.choice}>
          {renderPlans()}
          {chosen ? (
            <Text style={styles.small}>
              {`Renews every ${CYCLES[chosen.cycle].period} until you cancel. You can cancel any time in your Apple Account.`}
            </Text>
          ) : null}
        </View>

        {features.length > 0 ? (
          <View style={styles.features}>
            {features.map((feature) => (
              <View key={feature} style={styles.feature}>
                <Tick02Icon width={20} height={20} color={colors.accent} />
                <Text style={styles.featureText}>{feature}</Text>
              </View>
            ))}
          </View>
        ) : null}

        <View style={styles.links}>
          <QuietLinks
            links={[
              {
                label: isRestoring ? "Looking…" : "Restore purchases",
                onPress: isRestoring ? () => undefined : restore,
              },
              { label: "Terms", onPress: visit("/terms") },
              { label: "Privacy", onPress: visit("/privacy") },
            ]}
          />
        </View>
      </View>
    </OfferSheet>
  );
}

const useStyles = themedStyles((colors) => ({
  page: { gap: 24 },
  words: { gap: 6 },
  title: { color: colors.text, fontFamily: fonts.bold, fontSize: 32 },
  body: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 17,
    lineHeight: 24,
  },
  features: { gap: 14 },
  feature: { flexDirection: "row", gap: 12 },
  featureText: {
    flex: 1,
    color: colors.text,
    fontFamily: fonts.regular,
    fontSize: 16,
    lineHeight: 21,
  },
  choice: { gap: 14 },
  plans: { gap: 12 },
  small: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 14,
    lineHeight: 20,
  },
  // The links keep their own margin; pulled back, they line up with the words above.
  links: { marginHorizontal: -32, marginTop: -16 },
  footer: { gap: 12 },
  failure: {
    color: colors.dangerText,
    fontFamily: fonts.medium,
    fontSize: 15,
    lineHeight: 21,
    textAlign: "center",
    paddingHorizontal: 12,
  },
}));
