import type { ReactNode, RefObject } from "react";
import { Pressable, TextInput, type TextInputProps, View } from "react-native";
import Animated, {
  type SharedValue,
  useAnimatedStyle,
} from "react-native-reanimated";
import { ArrowUp02Icon } from "@/components/icons";
import { GlassSurface, type GlassSurfaceProps } from "./glass";
import { liquidGlassAvailable } from "./glass-support";
import { haptics } from "./haptics";
import { useMessageBoxButton } from "./message-box-button";
import { fonts, themedStyles, useColors, useThemeName } from "./theme";

export const MESSAGE_BOX_RADIUS = 28;
const MIN_INPUT = 44;
const MAX_INPUT = 160;
/** Any larger, and the hint and the third line no longer fit in it over a keyboard. */
const MAX_TEXT_SCALE = 2;

/** How a message's words are set. */
export const INPUT_TEXT = {
  fontFamily: fonts.regular,
  fontSize: 17,
  lineHeight: 23,
} as const;

interface SendButtonProps {
  isReady: boolean;
  onPress: () => void;
  testID?: string;
}

/** The arrow that sends what is written; blue once there is something to send. */
export function SendButton({ isReady, onPress, testID }: SendButtonProps) {
  const messageBoxButton = useMessageBoxButton();
  const colors = useColors();
  const styles = useStyles();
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
      <ArrowUp02Icon
        size={20}
        color={isReady ? colors.onAccent : colors.textMuted}
      />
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
    | "onSelectionChange"
  > {
  inputRef?: RefObject<TextInput | null>;
  /** What the message carries, over its words. */
  above?: ReactNode;
  /** The row under the words. */
  controls: ReactNode;
  glassStyle?: GlassSurfaceProps["glassStyle"];
  /** How visible the box is. Liquid Glass itself goes by its style, everything else by this. */
  shown?: SharedValue<number>;
}

/** Where a message is written, in glass: the words over a row of controls. */
export function MessageBox({
  inputRef,
  above,
  controls,
  glassStyle,
  shown,
  ...input
}: MessageBoxProps) {
  const theme = useThemeName();
  const colors = useColors();
  const styles = useStyles();
  const fade = useAnimatedStyle(() => ({ opacity: shown?.get() ?? 1 }));
  return (
    <Animated.View style={liquidGlassAvailable ? undefined : fade}>
      <GlassSurface
        style={styles.glass}
        glassStyle={glassStyle}
        // Clear glass over a white page is white: light tints it the message box's grey.
        tintColor={theme === "light" ? colors.bubble : undefined}
        fallbackColor={theme === "light" ? colors.bubble : undefined}
      >
        <Animated.View style={liquidGlassAvailable ? fade : undefined}>
          {above}
          <TextInput
            {...input}
            ref={inputRef}
            placeholderTextColor={colors.textMuted}
            multiline
            maxFontSizeMultiplier={MAX_TEXT_SCALE}
            selectionColor={colors.accent}
            cursorColor={colors.accent}
            style={styles.input}
          />
          <View style={styles.controls}>{controls}</View>
        </Animated.View>
      </GlassSurface>
    </Animated.View>
  );
}

const useStyles = themedStyles((colors) => ({
  glass: {
    borderRadius: MESSAGE_BOX_RADIUS,
    borderCurve: "continuous",
    overflow: "hidden",
  },
  // Its words decide the height. Told a height, iOS never says again that they outgrew it.
  input: {
    ...INPUT_TEXT,
    minHeight: MIN_INPUT,
    maxHeight: MAX_INPUT,
    color: colors.text,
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
}));
