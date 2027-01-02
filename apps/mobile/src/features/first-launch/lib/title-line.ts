import {
  Skia,
  type SkParagraph,
  type SkTypefaceFontProvider,
} from "@shopify/react-native-skia";
import { TITLE_FAMILY } from "./title-font";

/** Wider than any title, so none of them breaks. */
const ONE_LINE_PT = 10_000;
const TRACKING = -0.022;

/** Set one line of a title, by the desktop's tracking. */
export function setLine(
  text: string,
  size: number,
  font: SkTypefaceFontProvider,
): { paragraph: SkParagraph; width: number } {
  const paragraph = Skia.ParagraphBuilder.Make({}, font)
    .pushStyle({
      color: Skia.Color("#ffffff"),
      fontFamilies: [TITLE_FAMILY],
      fontSize: size,
      letterSpacing: TRACKING * size,
    })
    .addText(text)
    .build();
  paragraph.layout(ONE_LINE_PT);
  return { paragraph, width: paragraph.getLongestLine() };
}
