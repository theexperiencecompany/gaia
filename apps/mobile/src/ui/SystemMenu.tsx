import { Pressable } from "react-native";
import { showActions } from "@/components/card-kit/show-actions";
import { gaiaIconRegistry } from "@/components/icons";
import type { SystemMenuProps } from "./SystemMenu.types";

/** The menu as a sheet of actions; iOS has the system's glass one. */
export function SystemMenu({
  accessibilityLabel,
  trigger,
  header,
  sections,
}: SystemMenuProps) {
  const open = () =>
    showActions(
      [
        ...(header
          ? [
              {
                id: "header",
                label: header.title,
                icon: gaiaIconRegistry.UserCircleIcon,
                onPress: header.onPress,
              },
            ]
          : []),
        ...sections.flatMap(({ items }) =>
          items.map(({ label, icon, isDanger, onPress }) => ({
            id: label,
            label,
            icon: gaiaIconRegistry[icon],
            isDestructive: isDanger,
            onPress,
          })),
        ),
      ],
      () => undefined,
    );
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel}
      hitSlop={8}
      onPress={open}
    >
      {trigger}
    </Pressable>
  );
}
