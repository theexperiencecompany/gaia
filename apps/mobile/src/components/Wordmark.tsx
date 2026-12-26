import { Image, type ImageStyle } from "expo-image";
import type { StyleProp } from "react-native";
import { useThemeName } from "@/ui/theme";

const WORDMARKS = {
  dark: require("@/assets/icons/gaia-wordmark.webp"),
  light: require("@/assets/icons/gaia-wordmark-light.webp"),
} as const;

interface WordmarkProps {
  style: StyleProp<ImageStyle>;
  isLeft?: boolean;
  testID?: string;
}

/** GAIA's logo and name, in the ink that shows on this theme. */
export function Wordmark({ style, isLeft = false, testID }: WordmarkProps) {
  return (
    <Image
      source={WORDMARKS[useThemeName()]}
      style={style}
      contentFit="contain"
      contentPosition={isLeft ? "left" : "center"}
      accessibilityLabel="GAIA"
      testID={testID}
    />
  );
}
