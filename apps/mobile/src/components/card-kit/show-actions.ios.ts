import type { MenuAction } from "@gaia/shared/cards/menu";
import { ActionSheetIOS } from "react-native";
import { Uniwind } from "uniwind";
import { hold } from "@/lib/holds";

/** iPhone's own action sheet. */
export function showActions(
  actions: MenuAction[],
  onClose: () => void,
  title?: string,
) {
  const letGo = hold();
  ActionSheetIOS.showActionSheetWithOptions(
    {
      title,
      options: [...actions.map(({ label }) => label), "Cancel"],
      cancelButtonIndex: actions.length,
      destructiveButtonIndex: actions.flatMap(({ isDestructive }, index) =>
        isDestructive ? [index] : [],
      ),
      message: actions.length === 1 ? actions[0].hint : undefined,
      userInterfaceStyle: Uniwind.currentTheme === "light" ? "light" : "dark",
    },
    (index) => {
      letGo();
      onClose();
      actions[index]?.onPress();
    },
  );
}

/** The system draws its own sheet, so there is nothing to mount. */
export const ActionSheetHost = () => null;
