import { StyleSheet, Text } from "react-native";
import { INPUT_TEXT } from "@/ui/MessageBox";

interface CaretProbeProps {
  /** What is written up to the caret. */
  text: string;
  /** How wide the message box sets its lines. */
  width: number;
  /** How far along its line the caret is. */
  onCaret: (x: number) => void;
}

/** Finds the caret, which a text field does not tell: the same words, set the same way, unseen. */
export function CaretProbe({ text, width, onCaret }: CaretProbeProps) {
  return (
    <Text
      accessibilityElementsHidden
      importantForAccessibility="no-hide-descendants"
      pointerEvents="none"
      onTextLayout={({ nativeEvent }) =>
        onCaret(nativeEvent.lines.at(-1)?.width ?? 0)
      }
      style={[INPUT_TEXT, styles.unseen, { width }]}
    >
      {text}
    </Text>
  );
}

const styles = StyleSheet.create({
  unseen: { position: "absolute", top: 0, left: 0, opacity: 0 },
});
