import { StyleSheet, Text, View } from "react-native";
import { Field } from "@/components/card-kit/field";
import { colors, fonts } from "@/ui/theme";

/** Counting starts this close to the limit; from the first letter it would feel like a form. */
const COUNTER_WINDOW = 10;

interface OwnWordsFieldProps {
  label: string;
  placeholder: string;
  maxLength: number;
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
}

/** The line a catch-all answer opens, for an answer the list does not have. */
export function OwnWordsField({ maxLength, ...field }: OwnWordsFieldProps) {
  const left = maxLength - field.value.length;
  return (
    <View style={styles.root}>
      <Field
        {...field}
        maxLength={maxLength}
        isFocusedAtOnce
        error={left <= 0 ? `Keep it under ${maxLength} characters` : undefined}
      />
      {left > 0 && left <= COUNTER_WINDOW ? (
        <Text style={styles.count}>{`${field.value.length}/${maxLength}`}</Text>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { gap: 4 },
  count: {
    alignSelf: "flex-end",
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 12,
  },
});
