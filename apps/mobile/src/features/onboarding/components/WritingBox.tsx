import {
  type ReactNode,
  type RefObject,
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useState,
} from "react";
import { Keyboard, Pressable, StyleSheet, Text, View } from "react-native";
import { useSharedValue } from "react-native-reanimated";
import { Cancel01Icon } from "@/components/icons";
import { FloatingFooter, type FooterSpace } from "@/ui/FloatingFooter";
import { withGlass } from "@/ui/glass-support";
import { haptics } from "@/ui/haptics";
import { MessageBox, SendButton } from "@/ui/MessageBox";
import { useMessageBoxButton } from "@/ui/message-box-button";
import type { TextInputRef } from "@/ui/SearchField";
import { fonts, themedStyles, useColors } from "@/ui/theme";
import { useMotion } from "../motion";
import type { OwnWordsPrompt } from "../own-words-prompt";
import { useCue } from "../rehearsal";
import type { Writing } from "../thread-context";

const COUNTER_WINDOW = 10;

interface WritingBoxProps {
  /** Known before it opens: iOS gives a hint that arrives later no room. */
  prompt: OwnWordsPrompt;
  /** Null while it is closed. */
  writing: Writing | null;
  inputRef: RefObject<TextInputRef | null>;
  space: FooterSpace;
  onResize: (height: number) => void;
  onPutAway: () => void;
  /** Whether the keyboard went because they sent it away. */
  wasPutAway: () => boolean;
  /** Floats over it. */
  children?: ReactNode;
}

/**
 * Where an answer the list does not have is written. It is there from the start and only fades,
 * so opening it mounts nothing, and where it stands is the keyboard's business alone.
 */
export function WritingBox({
  prompt: { label, placeholder, maxLength },
  writing,
  inputRef,
  space,
  onResize,
  onPutAway,
  wasPutAway,
  children,
}: WritingBoxProps) {
  const colors = useColors();
  const styles = useStyles();
  const messageBoxButton = useMessageBoxButton();
  const {
    fade: { duration },
    isStill,
  } = useMotion();
  const isOpen = writing !== null;
  const [words, setWords] = useState("");
  // Closing keeps what is written until it has faded; opening starts afresh.
  const [wasOpen, setWasOpen] = useState(false);
  if (isOpen !== wasOpen) {
    setWasOpen(isOpen);
    if (writing) setWords(writing.initial ?? "");
  }
  const isEmpty = !words.trim();
  const left = maxLength - words.length;

  const shown = useSharedValue(0);
  useLayoutEffect(() => {
    shown.set(withGlass(isOpen, duration));
  }, [isOpen, shown, duration]);
  useLayoutEffect(() => {
    if (!isOpen) return;
    // Opened by a tap, it has the keyboard already; opened by coming back to it, not yet.
    if (!inputRef.current?.isFocused()) inputRef.current?.focus();
    return () => Keyboard.dismiss();
  }, [isOpen, inputRef]);

  const send = () => {
    if (!isEmpty) writing?.onSend(words.trim());
  };
  // Losing the keyboard says nothing about what they want. Putting it away with nothing written does.
  const onHide = useEffectEvent(() => {
    if (isEmpty && wasPutAway()) writing?.onLeave();
  });
  useEffect(() => {
    if (!isOpen) return;
    // With the keyboard, not after it; Android only says when it has gone.
    const willHide = Keyboard.addListener("keyboardWillHide", () => onHide());
    const didHide = Keyboard.addListener("keyboardDidHide", () => onHide());
    return () => {
      willHide.remove();
      didHide.remove();
    };
  }, [isOpen]);

  useCue("type", setWords);
  useCue("send", send);
  useCue("hideKeyboard", onPutAway);
  useCue("showKeyboard", () => inputRef.current?.focus());

  return (
    <View
      // Without this the view exists only while it is hidden: opening would move the input to
      // another native parent, and iOS takes the keyboard from an input that moves.
      collapsable={false}
      style={StyleSheet.absoluteFill}
      pointerEvents={isOpen ? "box-none" : "none"}
      accessibilityElementsHidden={!isOpen}
      importantForAccessibility={isOpen ? "auto" : "no-hide-descendants"}
    >
      <FloatingFooter space={space} onResize={onResize} shown={shown}>
        {children}
        <MessageBox
          inputRef={inputRef}
          testID="onboarding-own-words"
          accessibilityLabel={label}
          value={words}
          onChangeText={setWords}
          placeholder={placeholder}
          maxLength={maxLength}
          returnKeyType="send"
          submitBehavior="submit"
          onSubmitEditing={send}
          shown={shown}
          glassStyle={{
            style: isOpen ? "regular" : "none",
            animate: !isStill,
            animationDuration: duration / 1000,
          }}
          controls={
            <>
              <Pressable
                testID="onboarding-own-words-close"
                accessibilityRole="button"
                accessibilityLabel="Back to the answers"
                hitSlop={6}
                onPress={() => {
                  haptics.tap();
                  writing?.onLeave();
                }}
                style={({ pressed }) => [
                  messageBoxButton.round,
                  pressed && messageBoxButton.pressed,
                ]}
              >
                <Cancel01Icon size={18} color={colors.textSecondary} />
              </Pressable>
              <Text style={styles.count}>
                {isOpen && left <= COUNTER_WINDOW
                  ? `${words.length}/${maxLength}`
                  : ""}
              </Text>
              <SendButton
                testID="onboarding-own-words-send"
                isReady={!isEmpty}
                onPress={send}
              />
            </>
          }
        />
      </FloatingFooter>
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  count: {
    flex: 1,
    textAlign: "right",
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 13,
    fontVariant: ["tabular-nums"],
  },
}));
