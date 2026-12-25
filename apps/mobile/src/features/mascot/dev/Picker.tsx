import { Pressable, ScrollView, Text } from "react-native";
import { haptics } from "@/ui/haptics";
import { fonts, themedStyles } from "@/ui/theme";

interface PickerProps<T extends string> {
  title: string;
  options: readonly T[];
  value: T | null;
  /** Picking what is picked already takes it off. */
  onPick: (value: T | null) => void;
}

/** One row of things to try. */
export function Picker<T extends string>({
  title,
  options,
  value,
  onPick,
}: PickerProps<T>) {
  const styles = useStyles();
  return (
    <ScrollView
      horizontal
      showsHorizontalScrollIndicator={false}
      contentContainerStyle={styles.row}
    >
      <Text style={styles.title}>{title}</Text>
      {options.map((option) => {
        const isPicked = option === value;
        return (
          <Pressable
            key={option}
            accessibilityRole="button"
            accessibilityState={{ selected: isPicked }}
            onPress={() => {
              haptics.selection();
              onPick(isPicked ? null : option);
            }}
            style={[styles.option, isPicked && styles.picked]}
          >
            <Text style={[styles.label, isPicked && styles.pickedLabel]}>
              {option}
            </Text>
          </Pressable>
        );
      })}
    </ScrollView>
  );
}

const useStyles = themedStyles((colors) => ({
  row: { gap: 6, paddingHorizontal: 16, alignItems: "center" },
  title: {
    color: colors.textMuted,
    fontFamily: fonts.regular,
    fontSize: 12,
    width: 64,
  },
  option: {
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderRadius: 999,
    backgroundColor: colors.control,
  },
  picked: { backgroundColor: colors.contrast },
  label: { color: colors.text, fontFamily: fonts.medium, fontSize: 13 },
  pickedLabel: { color: colors.onContrast },
}));
