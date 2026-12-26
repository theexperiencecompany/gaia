import type { RefObject } from "react";
import { TextInput } from "react-native";
import { Search01Icon } from "@/components/icons";
import { GlassSurface } from "@/ui/glass";
import { fonts, themedStyles, useColors } from "@/ui/theme";

/** What a ref to one of the app's text inputs holds. */
export type TextInputRef = TextInput;

const HEIGHT = 44;

interface SearchFieldProps {
  /** What is searched, such as "Search chats"; also read out by screen readers. */
  label: string;
  value: string;
  onChange: (value: string) => void;
  autoFocus?: boolean;
  inputRef?: RefObject<TextInputRef | null>;
  testID?: string;
}

/** The one search field, in glass. */
export function SearchField({
  label,
  value,
  onChange,
  autoFocus,
  inputRef,
  testID,
}: SearchFieldProps) {
  const colors = useColors();
  const styles = useStyles();
  return (
    <GlassSurface interactive style={styles.field}>
      <Search01Icon size={18} color={colors.textMuted} />
      <TextInput
        ref={inputRef}
        autoFocus={autoFocus}
        testID={testID}
        accessibilityLabel={label}
        value={value}
        onChangeText={onChange}
        placeholder={label}
        placeholderTextColor={colors.textMuted}
        selectionColor={colors.accent}
        returnKeyType="search"
        autoCorrect={false}
        autoCapitalize="none"
        style={styles.input}
      />
    </GlassSurface>
  );
}

const useStyles = themedStyles((colors) => ({
  field: {
    height: HEIGHT,
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    paddingHorizontal: 14,
    borderRadius: HEIGHT / 2,
  },
  input: {
    flex: 1,
    height: HEIGHT,
    color: colors.text,
    fontFamily: fonts.regular,
    fontSize: 16,
  },
}));
