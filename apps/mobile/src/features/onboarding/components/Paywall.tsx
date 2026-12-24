import * as WebBrowser from "expo-web-browser";
import { useState } from "react";
import { Pressable, Text, View } from "react-native";
import { FloatingApps } from "@/features/billing/FloatingApps";
import type {
  PlanLength,
  PlanOffer,
  PlanStore,
} from "@/features/billing/offers";
import { webUrl } from "@/lib/constants";
import { haptics } from "@/ui/haptics";
import { MainButton } from "@/ui/MainButton";
import { fonts, themedStyles } from "@/ui/theme";
import type { Pitch } from "../pitch";
import { REACTIONS } from "../reactions";
import { useStage } from "../stage";
import { WORDS } from "../words";
import { StepFrame } from "./StepFrame";

const { paywall } = WORDS;
/** Closer on a short phone, where everything still has to be on one screen. */
const PROOF_BELOW = 26;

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

/** What GAIA has done for people so far. */
function Proof() {
  const styles = useStyles();
  return (
    <View style={styles.proof}>
      {paywall.proof.map(({ number, what }, nth) => (
        <View
          key={what}
          accessible
          accessibilityLabel={`${number} ${what}`}
          style={[styles.fact, nth > 0 && styles.nextFact]}
        >
          <Text style={styles.number}>{number}</Text>
          <Text style={styles.what}>{what}</Text>
        </View>
      ))}
    </View>
  );
}

interface PaywallProps {
  pitch: Pitch;
  titleTop: number;
  scale: number;
  store: PlanStore;
}

/** Hiring GAIA: the job they handed it first, two plans, and what it takes to change your mind. */
export function Paywall({ pitch, titleTop, scale, store }: PaywallProps) {
  const styles = useStyles();
  const { react } = useStage();
  const [picked, setPicked] = useState<PlanLength>("yearly");
  const [isBusy, setIsBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  /** One thing with the store at a time, and what went wrong in words. */
  const ask = async (request: () => Promise<string | null>) => {
    if (isBusy) return;
    setIsBusy(true);
    setProblem(null);
    setProblem(await request());
    setIsBusy(false);
  };
  const buy = () =>
    ask(async () => {
      const outcome = await store.buy(picked).catch((error: unknown) => {
        console.error("[billing] buying a plan failed:", error);
        return "failed" as const;
      });
      if (outcome === "bought") {
        haptics.success();
        react(REACTIONS.paid);
      }
      return outcome === "failed" ? paywall.failed : null;
    });
  const restore = () =>
    ask(async () => {
      const outcome = await store.restore().catch((error: unknown) => {
        console.error("[billing] restoring a plan failed:", error);
        return "failed" as const;
      });
      if (outcome === "failed") return paywall.restoreFailed;
      return outcome === "nothing" ? paywall.nothingToRestore : null;
    });
  const read = (path: string) => void WebBrowser.openBrowserAsync(webUrl(path));
  const links = [
    { label: paywall.restore, onPress: () => void restore() },
    { label: paywall.terms, onPress: () => read("/terms") },
    { label: paywall.privacy, onPress: () => read("/privacy") },
  ];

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
            <MainButton
              testID="onboarding-buy"
              label={paywall.go}
              isDisabled={isBusy}
              onPress={() => void buy()}
            />
            <Text style={styles.promise}>{paywall.promise}</Text>
            <View style={styles.links}>
              <Text style={styles.link}>{paywall.renews[picked]}</Text>
              {links.map(({ label, onPress }) => (
                <Pressable
                  key={label}
                  accessibilityRole="link"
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
        <View
          accessibilityRole="radiogroup"
          accessibilityLabel={paywall.name}
          style={styles.plans}
        >
          {store.offers.map((offer) => (
            <PlanBox
              key={offer.length}
              offer={offer}
              isPicked={offer.length === picked}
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
        <View style={{ marginTop: PROOF_BELOW * scale }}>
          <Proof />
        </View>
      </StepFrame>
    </>
  );
}

const useStyles = themedStyles((colors) => ({
  name: {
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
  plans: { flexDirection: "row", gap: 10, marginTop: 16, marginHorizontal: 4 },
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
  proof: { flexDirection: "row", justifyContent: "center" },
  fact: { width: 142, alignItems: "center" },
  nextFact: { borderLeftWidth: 1, borderLeftColor: colors.hairline },
  number: {
    color: colors.text,
    fontFamily: fonts.title,
    fontSize: 23,
    letterSpacing: -0.6,
  },
  what: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 14,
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
