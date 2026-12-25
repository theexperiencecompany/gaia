import { logoToneOf } from "@gaia/shared/icons";
import { StyleSheet } from "react-native";
import { useColors, useThemeName } from "./theme";

/** What a logo needs to be seen in light, measured by web from the file itself; nothing in dark. */
export function useLogoLook(src: string) {
  const theme = useThemeName();
  const colors = useColors();
  const tone = theme === "light" ? logoToneOf(src) : undefined;
  return {
    tintColor: tone === "flip" ? colors.text : undefined,
    edge:
      tone === "edge"
        ? {
            borderWidth: StyleSheet.hairlineWidth,
            borderColor: colors.hairlineStrong,
          }
        : undefined,
  };
}
