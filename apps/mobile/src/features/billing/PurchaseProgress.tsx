import type { Seller } from "@gaia/shared/api/generated";
import type { PurchasePhase } from "@gaia/shared/billing";
import { Image } from "expo-image";
import { useEffect } from "react";
import { AccessibilityInfo, Text, View } from "react-native";
import Animated from "react-native-reanimated";
import { RaisedButton } from "@/components/card-kit/raised-button";
import { confirmSignOut } from "@/features/auth/confirm-sign-out";
import { ThinkingDots } from "@/features/chat/components/chat/ThinkingRow";
import { appears, useMotion } from "@/features/onboarding/motion";
import { haptics } from "@/ui/haptics";
import { fonts, themedStyles } from "@/ui/theme";
import { OfferSheet, TITLE_GROWTH } from "./OfferSheet";
import { sayOtherAccount } from "./other-account";
import { usePurchaseDesk } from "./purchase-desk";
import { usePlan } from "./usePlan";

type ShownPhase = Exclude<
  PurchasePhase,
  { name: "idle" | "opening" | "failed" }
>;

const WORDS: Record<
  Exclude<ShownPhase["name"], "other-account">,
  { title: string; body: string }
> = {
  confirming: {
    title: "Confirming with Apple",
    body: "This takes a few seconds.",
  },
  unconfirmed: {
    title: "Almost there",
    body: "Apple took your payment, but we can't reach GAIA yet. We'll keep trying. You won't be charged twice.",
  },
  waiting: {
    title: "Waiting for approval",
    body: "We've sent the request. GAIA Pro turns on as soon as it's approved, and you can close this.",
  },
  done: {
    title: "You're all set.",
    body: "GAIA Pro is on, here and everywhere else you use GAIA.",
  },
  "already-pro": {
    title: "You already have GAIA Pro",
    body: "It's on for this account, so there's nothing to buy.",
  },
};

/** Where someone who already pays bought it. */
const BOUGHT: Record<Seller, string> = {
  dodo: "You bought it on the web, so there's nothing to buy here.",
  apple: "You bought it with Apple, so there's nothing to buy again.",
};

/** The one place to go on to from an answer that leaves something open. */
const LINKS = {
  "other-account": { label: "Get help", to: "/settings/help" },
  "already-pro": { label: "See your plan", to: "/settings/plan" },
} as const;

interface PurchaseProgressProps {
  phase: ShownPhase;
  onDone: () => void;
  /** Go on to the screen an answer points at, leaving this one. */
  onOpen: (screen: (typeof LINKS)[keyof typeof LINKS]["to"]) => void;
}

/** What happened after the tap on Subscribe, until there is nothing left to say. */
export function PurchaseProgress({
  phase,
  onDone,
  onOpen,
}: PurchaseProgressProps) {
  const styles = useStyles();
  const motion = useMotion();
  const { status } = usePlan();
  const { settleUnfinished } = usePurchaseDesk();
  const words =
    phase.name === "other-account"
      ? {
          title: "Bought on another account",
          body: sayOtherAccount(phase.account),
        }
      : WORDS[phase.name];
  const seller = phase.name === "already-pro" ? status?.seller : null;
  const { title } = words;
  const body = seller ? BOUGHT[seller] : words.body;
  const link =
    phase.name === "other-account" || phase.name === "already-pro"
      ? LINKS[phase.name]
      : null;
  useEffect(() => {
    if (phase.name === "done") haptics.success();
    AccessibilityInfo.announceForAccessibility(`${title}. ${body}`);
  }, [phase.name, title, body]);

  const button = {
    confirming: null,
    unconfirmed: {
      label: "Try again",
      onPress: () => void settleUnfinished(),
    },
    "other-account": { label: "Sign out", onPress: confirmSignOut },
    waiting: { label: "Done", onPress: onDone },
    done: { label: "Done", onPress: onDone },
    "already-pro": { label: "Done", onPress: onDone },
  }[phase.name];

  return (
    <OfferSheet
      testID={`purchase-${phase.name}`}
      isCentered
      onClose={onDone}
      footer={
        button ? (
          <RaisedButton isWide testID="purchase-action" {...button} />
        ) : null
      }
    >
      <Animated.View
        key={phase.name}
        entering={appears(motion)}
        style={styles.answer}
      >
        <Image
          source={require("@/assets/icons/gaialogo-mark.png")}
          style={styles.mark}
          contentFit="contain"
          accessible={false}
        />
        <Text
          style={styles.title}
          accessibilityRole="header"
          maxFontSizeMultiplier={TITLE_GROWTH}
        >
          {title}
        </Text>
        <Text style={styles.body}>{body}</Text>
        {phase.name === "confirming" ? (
          <View style={styles.dots}>
            <ThinkingDots />
          </View>
        ) : null}
        {link ? (
          <Text
            accessibilityRole="link"
            style={styles.link}
            onPress={() => onOpen(link.to)}
          >
            {link.label}
          </Text>
        ) : null}
      </Animated.View>
    </OfferSheet>
  );
}

const useStyles = themedStyles((colors) => ({
  answer: { alignItems: "center", gap: 12, paddingHorizontal: 12 },
  mark: { width: 56, height: 56, marginBottom: 12 },
  title: {
    color: colors.text,
    fontFamily: fonts.bold,
    fontSize: 26,
    textAlign: "center",
  },
  body: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 17,
    lineHeight: 24,
    textAlign: "center",
  },
  dots: { height: 32, justifyContent: "center" },
  link: {
    color: colors.accentText,
    fontFamily: fonts.medium,
    fontSize: 16,
    textAlign: "center",
    paddingVertical: 12,
    paddingHorizontal: 20,
  },
}));
