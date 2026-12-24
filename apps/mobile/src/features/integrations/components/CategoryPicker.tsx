import { ALL_CATEGORIES, getCategoryLabel } from "@gaia/shared/integrations";
import { Pressable, ScrollView, Text } from "react-native";
import { haptics } from "@/ui/haptics";
import { fonts, layout, themedStyles } from "@/ui/theme";

interface CategoryPickerProps {
  categories: readonly string[];
  selected: string;
  onSelect: (category: string) => void;
}

/** One row of categories to swipe through, reaching the screen's edges. */
export function CategoryPicker({
  categories,
  selected,
  onSelect,
}: CategoryPickerProps) {
  const styles = useStyles();
  return (
    <ScrollView
      horizontal
      showsHorizontalScrollIndicator={false}
      keyboardShouldPersistTaps="handled"
      style={styles.strip}
      contentContainerStyle={styles.row}
    >
      {[ALL_CATEGORIES, ...categories].map((category) => {
        const isSelected = category === selected;
        return (
          <Pressable
            key={category}
            testID={`category-${category}`}
            accessibilityRole="button"
            accessibilityState={{ selected: isSelected }}
            onPress={() => {
              haptics.selection();
              onSelect(category);
            }}
            style={[styles.pill, isSelected && styles.selected]}
          >
            <Text style={[styles.label, isSelected && styles.selectedLabel]}>
              {getCategoryLabel(category)}
            </Text>
          </Pressable>
        );
      })}
    </ScrollView>
  );
}

const useStyles = themedStyles((colors) => ({
  strip: { marginHorizontal: -layout.gutter, marginTop: -8 },
  row: { gap: 8, paddingHorizontal: layout.gutter },
  pill: {
    minHeight: 36,
    justifyContent: "center",
    paddingHorizontal: 14,
    borderRadius: 18,
    backgroundColor: colors.surface,
  },
  selected: { backgroundColor: colors.contrast },
  label: {
    color: colors.textSecondary,
    fontFamily: fonts.medium,
    fontSize: 14,
  },
  selectedLabel: { color: colors.onContrast },
}));
