import { type ReactNode, type RefObject, useState } from "react";
import {
  Pressable,
  StyleSheet,
  TextInput,
  type TextInputProps,
  View,
} from "react-native";
import { ArrowUp02Icon } from "@/components/icons";
import { GlassSurface } from "./glass";
import { haptics } from "./haptics";
import { colors, fonts } from "./theme";

export const MESSAGE_BOX_RADIUS = 28;
const MIN_INPUT = 44;
const MAX_INPUT = 160;
const BUTTON = 36;

interface SendButtonProps {
  isReady: boolean;
  onPress: () => void;
  testID?: string;
}

/** The arrow that sends what is written; blue once there is something to send. */
export function SendButton({ isReady, onPress, testID }: SendButtonProps) {
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      accessibilityLabel="Send message"
      accessibilityState={{ disabled: !isReady }}
      disabled={!isReady}
      hitSlop={6}
      onPress={() => {
        haptics.tap();
        onPress();
      }}
      style={({ pressed }) => [
        messageBoxButton.round,
        isReady && styles.ready,
        pressed && messageBoxButton.pressed,
      ]}
    >
      <ArrowUp02Icon size={20} color={isReady ? "#000000" : colors.textMuted} />
    </Pressable>
  );
}

interface MessageBoxProps
  extends Pick<
    TextInputProps,
    | "value"
    | "onChangeText"
    | "placeholder"
    | "accessibilityLabel"
    | "testID"
    | "maxLength"
    | "autoFocus"
    | "onBlur"
    | "onSubmitEditing"
    | "submitBehavior"
    | "returnKeyType"
  > {
  inputRef?: RefObject<TextInput | null>;
  /** What the message carries, over its words. */
  above?: ReactNode;
  /** The row under the words. */
  controls: ReactNode;
}

/** Where a message is written, in glass: the words over a row of controls. */
export function MessageBox({
  inputRef,
  above,
  controls,
  ...input
}: MessageBoxProps) {
  const [height, setHeight] = useState(MIN_INPUT);
  return (
    <GlassSurface style={styles.glass} fallbackColor="rgba(39,39,42,0.9)">
      {above}
      <TextInput
        {...input}
        ref={inputRef}
        placeholderTextColor={colors.textMuted}
        multiline
        selectionColor={colors.accent}
        cursorColor={colors.accent}
        onContentSizeChange={({ nativeEvent }) =>
          setHeight(
            Math.min(
              MAX_INPUT,
              Math.max(MIN_INPUT, nativeEvent.contentSize.height + 4),
            ),
          )
        }
        style={[styles.input, { height }]}
      />
      <View style={styles.controls}>{controls}</View>
    </GlassSurface>
  );
}

/** Every round button in the box looks like this. */
export const messageBoxButton = StyleSheet.create({
  round: {
    width: BUTTON,
    height: BUTTON,
    borderRadius: BUTTON / 2,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: colors.surfaceStrong,
  },
  pressed: { opacity: 0.8, transform: [{ scale: 0.95 }] },
});

const styles = StyleSheet.create({
  glass: {
    borderRadius: MESSAGE_BOX_RADIUS,
    borderCurve: "continuous",
    overflow: "hidden",
  },
  input: {
    color: colors.text,
    fontFamily: fonts.regular,
    fontSize: 17,
    lineHeight: 23,
    paddingHorizontal: 18,
    paddingTop: 14,
    paddingBottom: 4,
    margin: 0,
  },
  ready: { backgroundColor: colors.accent },
  controls: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    paddingHorizontal: 10,
    paddingTop: 4,
    paddingBottom: 10,
  },
});
