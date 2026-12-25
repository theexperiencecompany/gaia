import {
  Skia,
  type SkParagraph,
  type SkTypefaceFontProvider,
} from "@shopify/react-native-skia";
import { TITLE_FAMILY } from "./title-font";

/** Wider than any title, so none of them breaks. */
const ONE_LINE_PT = 10_000;
const TRACKING = -0.022;
/** The face has no apostrophe: its comma, lifted, with a little less room round it. */
const MARK = { lift: 0.6, before: -0.01, after: -0.02 };

/** Letters set together, and where they go in their line. */
interface Piece {
  paragraph: SkParagraph;
  x: number;
  y: number;
}

/** Set one line of a title, by the desktop's tracking. */
export function setLine(
  text: string,
  size: number,
  font: SkTypefaceFontProvider,
): { pieces: Piece[]; width: number } {
  const write = (letters: string) => {
    const paragraph = Skia.ParagraphBuilder.Make({}, font)
      .pushStyle({
        color: Skia.Color("#ffffff"),
        fontFamilies: [TITLE_FAMILY],
        fontSize: size,
        letterSpacing: TRACKING * size,
      })
      .addText(letters)
      .build();
    paragraph.layout(ONE_LINE_PT);
    return paragraph;
  };
  const pieces: Piece[] = [];
  let x = 0;
  text.split("’").forEach((part, i) => {
    if (i > 0) {
      const mark = write(",");
      pieces.push({
        paragraph: mark,
        x: x + MARK.before * size,
        y: -MARK.lift * size,
      });
      x += mark.getLongestLine() + (MARK.before + MARK.after) * size;
    }
    const paragraph = write(part);
    pieces.push({ paragraph, x, y: 0 });
    x += paragraph.getLongestLine();
  });
  return { pieces, width: x };
}
