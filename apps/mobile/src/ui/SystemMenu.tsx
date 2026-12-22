import { Pressable } from "react-native";
import { showActions } from "@/components/card-kit/show-actions";
import type { SystemMenuProps } from "./SystemMenu.types";

/** The menu as an action list; iOS has the system's glass one. */
export function SystemMenu({
  accessibilityLabel,
  trigger,
  sections,
}: SystemMenuProps) {
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel}
      hitSlop={8}
      onPress={() =>
        showActions(
          sections.flatMap(({ items }) =>
            items.map(({ label, isDanger, onPress }) => ({
              id: label,
              label,
              isDestructive: isDanger,
              onPress,
            })),
          ),
          () => undefined,
        )
      }
    >
      {trigger}
    </Pressable>
  );
}
