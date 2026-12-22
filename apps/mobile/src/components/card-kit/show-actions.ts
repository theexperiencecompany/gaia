import type { MenuAction } from "@gaia/shared/cards/menu";
import { Alert } from "react-native";

/** Android's own dialog; iPhone's action sheet is in show-actions.ios.ts. */
export function showActions(actions: MenuAction[], onClose: () => void) {
  Alert.alert(
    "Options",
    actions.length === 1 ? actions[0].hint : undefined,
    [
      ...actions.map(({ label, isDestructive, onPress }) => ({
        text: label,
        style: isDestructive ? ("destructive" as const) : undefined,
        onPress: () => {
          onClose();
          onPress();
        },
      })),
      { text: "Cancel", style: "cancel" as const, onPress: onClose },
    ],
    { cancelable: true, onDismiss: onClose },
  );
}
