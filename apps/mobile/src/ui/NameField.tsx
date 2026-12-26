import { TextInput } from "react-native";
import { fonts, themedStyles, useColors } from "./theme";

interface NameFieldProps {
  label: string;
  value: string;
  maxLength: number;
  onChange: (value: string) => void;
  onFocus?: () => void;
  onBlur?: () => void;
  testID?: string;
}

/** A name written where it is read: tapping it edits it in place. */
export function NameField({
  label,
  value,
  maxLength,
  onChange,
  onFocus,
  onBlur,
  testID,
}: NameFieldProps) {
  const colors = useColors();
  const styles = useStyles();
  return (
    <TextInput
      testID={testID}
      accessibilityLabel={label}
      value={value}
      onChangeText={onChange}
      onFocus={onFocus}
      onBlur={onBlur}
      maxLength={maxLength}
      maxFontSizeMultiplier={1.3}
      selectTextOnFocus
      autoCorrect={false}
      returnKeyType="done"
      selectionColor={colors.accent}
      style={styles.name}
    />
  );
}

const useStyles = themedStyles((colors) => ({
  name: {
    minWidth: 120,
    height: 40,
    padding: 0,
    color: colors.text,
    fontFamily: fonts.title,
    fontSize: 21,
    letterSpacing: -0.4,
    textAlign: "center",
  },
}));
