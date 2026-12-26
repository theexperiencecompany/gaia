import { Image } from "expo-image";
import { useState } from "react";
import { ActivityIndicator, Pressable, Text } from "react-native";
import { CheckmarkCircle02Icon } from "@/components/icons";
import { artSource } from "@/features/mascot/lib/art";
import { haptics } from "@/ui/haptics";
import { MainButton } from "@/ui/MainButton";
import { fonts, themedStyles, useColors } from "@/ui/theme";
import type { InboxPort } from "../onboarding-ports.types";
import { REACTIONS } from "../reactions";
import { useStage } from "../stage";
import { WORDS } from "../words";
import { QuietButton } from "./QuietButton";
import { StepFrame } from "./StepFrame";

interface InboxStepProps {
  titleTop: number;
  inbox: InboxPort;
  onDone: () => void;
}

/** Connect Gmail, or leave it for later. */
export function InboxStep({ titleTop, inbox, onDone }: InboxStepProps) {
  const { react } = useStage();
  const colors = useColors();
  const styles = useStyles();
  const [status, setStatus] = useState<
    "idle" | "connecting" | "connected" | "failed"
  >("idle");
  // The sign-in's own answer counts at once, also when the list is slow to follow.
  const isConnected = inbox.isConnected || status === "connected";
  const isConnecting = status === "connecting";

  const connect = async () => {
    haptics.tap();
    setStatus("connecting");
    react({ state: "connecting", ms: 30_000 });
    const outcome = await inbox.connect().catch((error: unknown) => {
      console.warn("[onboarding] Gmail did not connect:", error);
      return "failed" as const;
    });
    setStatus(outcome === "dismissed" ? "idle" : outcome);
    react(outcome === "connected" ? REACTIONS.kept : REACTIONS.needDropped);
    if (outcome === "connected") haptics.success();
  };

  return (
    <StepFrame
      titleTop={titleTop}
      title={WORDS.inbox.title}
      line={WORDS.inbox.line}
      footer={
        <>
          <MainButton
            testID="onboarding-inbox-continue"
            label={WORDS.inbox.go}
            isDisabled={!isConnected}
            onPress={onDone}
          />
          {isConnected ? null : (
            <QuietButton
              testID="onboarding-inbox-later"
              label={WORDS.inbox.later}
              onPress={() => {
                react(REACTIONS.later);
                onDone();
              }}
            />
          )}
        </>
      }
    >
      <Pressable
        testID="onboarding-connect-gmail"
        accessibilityRole="button"
        accessibilityLabel={
          isConnected
            ? `${WORDS.inbox.app}, ${WORDS.inbox.connected}`
            : `${WORDS.inbox.connect} ${WORDS.inbox.app}`
        }
        accessibilityState={{ busy: isConnecting, disabled: isConnected }}
        disabled={isConnected || isConnecting}
        onPress={() => void connect()}
        style={({ pressed }) => [styles.row, pressed && styles.pressed]}
      >
        <Image source={artSource("apps/gmail.webp")} style={styles.logo} />
        <Text style={styles.app}>{WORDS.inbox.app}</Text>
        {isConnected ? (
          <CheckmarkCircle02Icon size={22} color={colors.success} />
        ) : isConnecting ? (
          <ActivityIndicator color={colors.textSecondary} />
        ) : (
          <Text style={styles.connect}>{WORDS.inbox.connect}</Text>
        )}
      </Pressable>
      {status === "failed" ? (
        <Text accessibilityLiveRegion="polite" style={styles.failed}>
          {WORDS.inbox.failed}
        </Text>
      ) : null}
    </StepFrame>
  );
}

const useStyles = themedStyles((colors) => ({
  row: {
    minHeight: 64,
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    marginTop: 12,
    marginHorizontal: 4,
    paddingLeft: 10,
    paddingRight: 18,
    borderRadius: 20,
    borderCurve: "continuous",
    backgroundColor: colors.bgElevated,
  },
  pressed: { opacity: 0.8 },
  logo: { width: 36, height: 36 },
  app: {
    flex: 1,
    color: colors.text,
    fontFamily: fonts.medium,
    fontSize: 16,
  },
  connect: { color: colors.text, fontFamily: fonts.semibold, fontSize: 16 },
  failed: {
    marginTop: 12,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 15,
    textAlign: "center",
  },
}));
