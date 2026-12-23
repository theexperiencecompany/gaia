import {
  type ReactNode,
  type RefObject,
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useState,
} from "react";
import { Keyboard, Pressable, StyleSheet, Text, View } from "react-native";
import { useSharedValue, withTiming } from "react-native-reanimated";
import { Cancel01Icon } from "@/components/icons";
import { FloatingFooter, type FooterSpace } from "@/ui/FloatingFooter";
import { haptics } from "@/ui/haptics";
import { MessageBox, SendButton } from "@/ui/MessageBox";
import { messageBoxButton } from "@/ui/message-box-button";
import type { TextInputRef } from "@/ui/SearchField";
import { colors, fonts } from "@/ui/theme";
import { useMotion } from "../motion";
import { useCue } from "../rehearsal";
import type { Writing } from "../thread-context";

const COUNTER_WINDOW = 10;

interface WritingBoxProps {
  /** Null while it is closed. */
  writing: Writing | null;
  inputRef: RefObject<TextInputRef | null>;
  space: FooterSpace;
  onResize: (height: number) => void;
  /** Floats over it. */
  children?: ReactNode;
}

/**
 * Where an answer the list does not have is written. It is there from the start and only fades,
 * so opening it mounts nothing, and where it stands is the keyboard's business alone.
 */
export function WritingBox({
  writing,
  inputRef,
  space,
  onResize,
  children,
}: WritingBoxProps) {
  const { fade, isStill } = useMotion();
  const isOpen = writing !== null;
  const [last, setLast] = useState(writing);
  const [words, setWords] = useState("");
  // Closing keeps what it said until it has faded; opening starts afresh.
  if (writing !== null && writing !== last) {
    setLast(writing);
  }
  const [wasOpen, setWasOpen] = useState(false);
  if (isOpen !== wasOpen) {
    setWasOpen(isOpen);
    if (writing) setWords(writing.initial ?? "");
  }
  const { label, placeholder, maxLength = 0 } = writing ?? last ?? {};
  const isEmpty = !words.trim();
  const left = maxLength - words.length;

  const shown = useSharedValue(0);
  useLayoutEffect(() => {
    shown.set(withTiming(isOpen ? 1 : 0, fade));
  }, [isOpen, shown, fade]);
  useLayoutEffect(() => {
    if (!isOpen) return;
    // Opened by a tap, it has the keyboard already; opened by coming back to it, not yet.
    if (!inputRef.current?.isFocused()) inputRef.current?.focus();
    return () => Keyboard.dismiss();
  }, [isOpen, inputRef]);

  const send = () => {
    if (!isEmpty) writing?.onSend(words.trim());
  };
  // Losing focus says nothing about what they want. A keyboard put away with nothing written does.
  const whenPutAway = useEffectEvent(() => {
    if (isEmpty) writing?.onLeave();
  });
  useEffect(() => {
    if (!isOpen) return;
    let wasUp = false;
    const onHide = () => {
      if (wasUp) whenPutAway();
      wasUp = false;
    };
    const didShow = Keyboard.addListener("keyboardDidShow", () => {
      wasUp = true;
    });
    // With the keyboard, not after it; Android only says when it has gone.
    const willHide = Keyboard.addListener("keyboardWillHide", onHide);
    const didHide = Keyboard.addListener("keyboardDidHide", onHide);
    return () => {
      didShow.remove();
      willHide.remove();
      didHide.remove();
    };
  }, [isOpen]);

  useCue("type", setWords);
  useCue("send", send);
  useCue("hideKeyboard", () => Keyboard.dismiss());
  useCue("showKeyboard", () => inputRef.current?.focus());

  return (
    <View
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
          maxLength={maxLength || undefined}
          returnKeyType="send"
          submitBehavior="submit"
          onSubmitEditing={send}
          shown={shown}
          glassStyle={{
            style: isOpen ? "regular" : "none",
            animate: !isStill,
            animationDuration: fade.duration / 1000,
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

const styles = StyleSheet.create({
  count: {
    flex: 1,
    textAlign: "right",
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 13,
    fontVariant: ["tabular-nums"],
  },
});
