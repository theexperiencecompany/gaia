import * as WebBrowser from "expo-web-browser";
import { useEffect, useEffectEvent, useState } from "react";
import { Pressable, Text, View } from "react-native";
import { FloatingApps } from "@/features/billing/FloatingApps";
import type {
  PlanLength,
  PlanOffer,
  PlanStore,
} from "@/features/billing/offers";
import { PurchaseSheet } from "@/features/billing/PurchaseSheet";
import { webUrl } from "@/lib/constants";
import { haptics } from "@/ui/haptics";
import { MainButton } from "@/ui/MainButton";
import { fonts, themedStyles } from "@/ui/theme";
import type { Asking } from "../hooks/useAsking";
import type { Pitch } from "../pitch";
import { REACTIONS } from "../reactions";
import { useStage } from "../stage";
import { WORDS } from "../words";
import { StepFrame } from "./StepFrame";

const { paywall } = WORDS;

interface PlanBoxProps {
  offer: PlanOffer;
  isPicked: boolean;
  onPick: () => void;
}

/** One plan: what is charged is the largest thing on it. */
function PlanBox({ offer, isPicked, onPick }: PlanBoxProps) {
  const styles = useStyles();
  const { length, price, perMonth, saving } = offer;
  const every = length === "yearly" ? paywall.aYear : paywall.aMonth;
  return (
    <Pressable
      testID={`plan-${length}`}
      accessibilityRole="radio"
      accessibilityLabel={[
        paywall[length],
        `${price} ${every}`,
        perMonth && `${perMonth} ${paywall.aMonth}`,
        saving,
      ]
        .filter(Boolean)
        .join(", ")}
      accessibilityState={{ checked: isPicked }}
      onPress={() => {
        haptics.selection();
        onPick();
      }}
      style={[styles.plan, isPicked && styles.pickedPlan]}
    >
      {saving ? (
        <View style={styles.saving}>
          <Text style={styles.savingText}>{saving}</Text>
        </View>
      ) : null}
      <Text style={styles.planName}>{paywall[length]}</Text>
      <Text style={styles.price} numberOfLines={1} adjustsFontSizeToFit>
        {price}
      </Text>
      <Text style={styles.every}>
        {perMonth ? `${perMonth} ${paywall.aMonth}` : every}
      </Text>
    </Pressable>
  );
}

/** Where the plans will be, while the store is asked for their prices. */
function EmptyPlans() {
  const styles = useStyles();
  return (
    <View
      testID="plans-loading"
      accessible
      accessibilityLabel={paywall.loading}
      style={styles.plans}
    >
      <View style={styles.plan} />
      <View style={styles.plan} />
    </View>
  );
}

interface PaywallProps {
  pitch: Pitch;
  titleTop: number;
  scale: number;
  store: PlanStore;
  /** Looking at their plan again, once it is paid. */
  planCheck: Asking;
}

/** Hiring GAIA: the job they handed it first, two plans, and what it takes to change your mind. */
export function Paywall({
  pitch,
  titleTop,
  scale,
  store,
  planCheck,
}: PaywallProps) {
  const styles = useStyles();
  const { react } = useStage();
  const [picked, setPicked] = useState<PlanLength>("yearly");
  const { status, offers, phase, isBusy, problem } = store;
  const chosen = offers.find(({ length }) => length === picked) ?? offers[0];
  const isPaid = phase.name === "done";
  const celebrate = useEffectEvent(() => {
    haptics.success();
    react(REACTIONS.paid);
  });
  useEffect(() => {
    if (isPaid) celebrate();
  }, [isPaid]);

  // The plan step is left by itself as soon as the account says Pro is on.
  if (isPaid)
    return (
      <StepFrame
        titleTop={titleTop}
        title={paywall.paid}
        line={paywall.paidLine}
        isHeadline
        footer={
          <MainButton
            testID="onboarding-paid"
            label={paywall.paidGo}
            isDisabled={planCheck.isWaiting}
            onPress={planCheck.ask}
          />
        }
      />
    );

  const read = (path: string) => void WebBrowser.openBrowserAsync(webUrl(path));
  const links = [
    { label: paywall.restore, onPress: store.restore },
    { label: paywall.terms, onPress: () => read("/terms") },
    { label: paywall.privacy, onPress: () => read("/privacy") },
  ];
  const plans = () => {
    if (status === "loading") return <EmptyPlans />;
    if (!chosen)
      return <Text style={styles.unreachable}>{paywall.unreachable}</Text>;
    return (
      <View
        accessibilityRole="radiogroup"
        accessibilityLabel={paywall.name}
        style={styles.plans}
      >
        {offers.map((offer) => (
          <PlanBox
            key={offer.length}
            offer={offer}
            isPicked={offer === chosen}
            onPick={() => {
              setPicked(offer.length);
              react(
                offer.length === "yearly"
                  ? REACTIONS.yearPicked
                  : REACTIONS.monthPicked,
              );
            }}
          />
        ))}
      </View>
    );
  };

  return (
    <>
      <FloatingApps scale={scale} />
      <StepFrame
        titleTop={titleTop}
        title={pitch.headline}
        line={pitch.line}
        isHeadline
        footer={
          <>
            {problem ? (
              <Text accessibilityLiveRegion="polite" style={styles.problem}>
                {problem}
              </Text>
            ) : null}
            {chosen ? (
              <MainButton
                testID="onboarding-buy"
                label={paywall.go}
                isDisabled={isBusy}
                onPress={() => store.buy(chosen.length)}
              />
            ) : null}
            {status === "unreachable" ? (
              <MainButton
                testID="onboarding-plans-retry"
                label={paywall.retry}
                onPress={store.retry}
              />
            ) : null}
            <Text style={styles.promise}>{paywall.promise}</Text>
            <View style={styles.links}>
              {chosen ? (
                <Text style={styles.link}>{paywall.renews[chosen.length]}</Text>
              ) : null}
              {links.map(({ label, onPress }) => (
                <Pressable
                  key={label}
                  accessibilityRole="link"
                  accessibilityState={{ disabled: isBusy }}
                  disabled={isBusy}
                  hitSlop={10}
                  onPress={onPress}
                >
                  <Text style={styles.link}>{label}</Text>
                </Pressable>
              ))}
            </View>
          </>
        }
      >
        <Text style={styles.name}>{paywall.name}</Text>
        <Text testID="plan-includes" style={styles.includes}>
          {paywall.includes}
        </Text>
        {plans()}
      </StepFrame>
      <PurchaseSheet phase={phase} onDismiss={store.dismiss} />
    </>
  );
}

const useStyles = themedStyles((colors) => ({
  name: {
    marginTop: 12,
    color: colors.text,
    fontFamily: fonts.medium,
    fontSize: 14,
    lineHeight: 18,
    textAlign: "center",
  },
  includes: {
    marginTop: 2,
    paddingHorizontal: 16,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 13,
    lineHeight: 17,
    textAlign: "center",
  },
  // The saving stands out above its box, and must stay clear of the words.
  plans: { flexDirection: "row", gap: 10, marginTop: 24, marginHorizontal: 4 },
  unreachable: {
    marginTop: 24,
    paddingHorizontal: 16,
    color: colors.text,
    fontFamily: fonts.regular,
    fontSize: 16,
    lineHeight: 22,
    textAlign: "center",
  },
  plan: {
    flex: 1,
    minHeight: 92,
    paddingVertical: 13,
    paddingHorizontal: 15,
    borderRadius: 22,
    borderCurve: "continuous",
    borderWidth: 2.5,
    borderColor: "transparent",
    backgroundColor: colors.bgElevated,
  },
  pickedPlan: { borderColor: colors.contrast },
  saving: {
    position: "absolute",
    right: 10,
    top: -13,
    paddingHorizontal: 9,
    paddingVertical: 5,
    borderRadius: 12,
    backgroundColor: colors.contrast,
  },
  savingText: {
    color: colors.onContrast,
    fontFamily: fonts.semibold,
    fontSize: 12,
  },
  planName: {
    color: colors.textSecondary,
    fontFamily: fonts.medium,
    fontSize: 14,
  },
  price: {
    marginTop: 2,
    color: colors.text,
    fontFamily: fonts.title,
    fontSize: 21,
    letterSpacing: -0.4,
  },
  every: {
    marginTop: 2,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 13,
  },
  problem: {
    marginBottom: 8,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 14,
    textAlign: "center",
  },
  promise: {
    marginTop: 8,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 14,
    textAlign: "center",
  },
  links: { flexDirection: "row", justifyContent: "center", gap: 18 },
  link: {
    color: colors.textMuted,
    fontFamily: fonts.regular,
    fontSize: 12.5,
  },
}));
