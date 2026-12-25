import type { ReactNode } from "react";
import { useEffect } from "react";
import { Keyboard, Pressable, StyleSheet, Text, View } from "react-native";
import Animated, {
  FadeIn,
  useAnimatedStyle,
  useSharedValue,
  withTiming,
} from "react-native-reanimated";
import {
  useSafeAreaFrame,
  useSafeAreaInsets,
} from "react-native-safe-area-context";
import { GaiaSlot, SLOT_SIZES } from "@/features/chat/gaia/slots";
import { type FooterSpace, FooterSpacer } from "@/ui/FloatingFooter";
import { fonts, layout, themedStyles } from "@/ui/theme";
import { CaretProbe } from "./CaretProbe";
import { FirstStepsBar } from "./FirstStepsBar";
import { Suggestions } from "./Suggestions";
import type { NewChat } from "./useNewChat";

/** Everything below is drawn for a phone this tall, and moves up on a shorter one. */
const DRAWN_HEIGHT = 844;
const BAR_TOP = 60;
/** GAIA's middle, from under the notch. */
const GAIA_Y = { hero: 225, writing: 191, steps: 415 };
/** Without the bar GAIA has its room too. */
const NO_BAR = 16;
const WORDS_BELOW = 26;
const FADE = { duration: 180 };
/** From the screen's edge to the words in the message box. */
const BOX_INSET = 30;

/** What gives way while someone writes: it fades, and can no longer be touched. */
function GivesWay({
  isGone,
  children,
}: {
  isGone: boolean;
  children: ReactNode;
}) {
  const shown = useSharedValue(isGone ? 0 : 1);
  useEffect(() => {
    shown.set(withTiming(isGone ? 0 : 1, FADE));
  }, [shown, isGone]);
  const style = useAnimatedStyle(() => ({ opacity: shown.get() }));
  return (
    <Animated.View
      pointerEvents={isGone ? "none" : "box-none"}
      accessibilityElementsHidden={isGone}
      importantForAccessibility={isGone ? "no-hide-descendants" : "auto"}
      style={style}
    >
      {children}
    </Animated.View>
  );
}

interface NewChatPageProps {
  chat: NewChat;
  footerSpace: FooterSpace;
  onSuggestion: (text: string) => void;
}

/** A chat with nothing in it yet: GAIA in the middle of your day, and a few things to ask for. */
export function NewChatPage({
  chat,
  footerSpace,
  onSuggestion,
}: NewChatPageProps) {
  const styles = useStyles();
  const { top } = useSafeAreaInsets();
  const { width, height } = useSafeAreaFrame();
  const { opening, suggestions, steps, isWriting, isStepsOpen } = chat;
  const scale = Math.min(1, height / DRAWN_HEIGHT);
  const place = isWriting ? "writing" : isStepsOpen ? "steps" : "hero";
  const drawnY = GAIA_Y[place] - (steps ? 0 : NO_BAR);
  const middle = top + drawnY * (isStepsOpen ? 1 : scale);
  const half = SLOT_SIZES[place] / 2;

  return (
    <View style={styles.page} testID="new-chat-hero">
      <Pressable
        accessible={false}
        onPress={Keyboard.dismiss}
        style={StyleSheet.absoluteFill}
      />
      <CaretProbe
        text={chat.uptoCaret}
        width={width - 2 * BOX_INSET}
        onCaret={(x) => chat.onCaret(BOX_INSET + x - width / 2)}
      />
      <GaiaSlot
        key={place}
        name={place}
        style={[styles.gaia, { top: middle - half, left: width / 2 - half }]}
      />
      <View
        pointerEvents="none"
        style={[styles.words, { top: middle + half + WORDS_BELOW * scale }]}
      >
        <GivesWay isGone={isWriting}>
          <Animated.View key={opening.greeting} entering={FadeIn}>
            <Text
              testID="new-chat-greeting"
              accessibilityRole="header"
              numberOfLines={2}
              maxFontSizeMultiplier={1.4}
              style={styles.greeting}
            >
              {opening.greeting}
            </Text>
            {opening.line ? (
              <Text style={styles.line} maxFontSizeMultiplier={1.6}>
                {opening.line}
              </Text>
            ) : null}
          </Animated.View>
        </GivesWay>
      </View>

      <View pointerEvents="box-none" style={styles.bottom}>
        <GivesWay isGone={isWriting || isStepsOpen}>
          <Suggestions
            key={suggestions[0]?.prompt}
            all={suggestions}
            isQuiet={chat.isQuiet}
            onPick={onSuggestion}
          />
        </GivesWay>
        <FooterSpacer {...footerSpace} />
      </View>

      {steps ? (
        <View
          pointerEvents="box-none"
          style={[styles.bar, { top: top + BAR_TOP }]}
        >
          <GivesWay isGone={isWriting}>
            <FirstStepsBar
              steps={steps}
              isOpen={isStepsOpen}
              onToggle={chat.toggleSteps}
              onStep={chat.onStep}
            />
          </GivesWay>
        </View>
      ) : null}
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  page: { flex: 1 },
  gaia: { position: "absolute" },
  words: { position: "absolute", left: 28, right: 28 },
  greeting: {
    color: colors.text,
    fontFamily: fonts.title,
    fontSize: 26,
    lineHeight: 32,
    letterSpacing: -0.5,
    textAlign: "center",
  },
  line: {
    marginTop: 5,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 16,
    lineHeight: 21,
    textAlign: "center",
  },
  bottom: { flex: 1, justifyContent: "flex-end" },
  bar: { position: "absolute", left: layout.gutter, right: layout.gutter },
}));
