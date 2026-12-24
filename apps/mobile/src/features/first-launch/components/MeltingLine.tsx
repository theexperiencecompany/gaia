import {
  Blur,
  Group,
  Paint,
  Paragraph,
  Skia,
  type SkParagraph,
  type SkTypefaceFontProvider,
} from "@shopify/react-native-skia";
import { useEffect, useEffectEvent, useMemo } from "react";
import {
  Easing,
  useDerivedValue,
  useSharedValue,
  withDelay,
  withTiming,
} from "react-native-reanimated";
import { scheduleOnRN } from "react-native-worklets";
import { TITLE_FAMILY } from "../lib/title-font";

const COMES = Easing.bezier(0.2, 0, 0, 1);
const GOES = Easing.bezier(0.4, 0, 0.6, 1);
const COMING = { blur: 18, scale: 1.06 };
const GOING = { blur: 16, scale: 0.95 };
/** Wider than any title, so none of them breaks. */
const ONE_LINE_PT = 10_000;
const TRACKING = -0.022;
/** The face has no apostrophe: its comma, lifted, with a little less room round it. */
const MARK = { lift: 0.6, before: -0.01, after: -0.02 };

interface Piece {
  paragraph: SkParagraph;
  x: number;
  y: number;
}

function setLine(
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

export interface MeltingLineProps {
  text: string;
  size: number;
  font: SkTypefaceFontProvider;
  /** The middle of the line, and its top. */
  x: number;
  y: number;
  isSlow: boolean;
  /** How long it waits before it comes; null has it there already. */
  wait: number | null;
  isLeaving: boolean;
  slowness: number;
  onGone: () => void;
}

/** One line of a title: it comes into focus where the last one goes out of it. */
export function MeltingLine({
  text,
  size,
  font,
  x,
  y,
  isSlow,
  wait,
  isLeaving,
  slowness,
  onGone,
}: MeltingLineProps) {
  const { pieces, width } = useMemo(
    () => setLine(text, size, font),
    [text, size, font],
  );
  const come = useSharedValue(wait === null ? 1 : 0);
  const go = useSharedValue(0);

  // It comes once, the way it was told to then.
  const arrive = useEffectEvent(() => {
    if (wait === null) return;
    const duration = (isSlow ? 1000 : 680) * slowness;
    come.set(
      withDelay(wait * slowness, withTiming(1, { duration, easing: COMES })),
    );
  });
  useEffect(() => arrive(), []);
  useEffect(() => {
    if (!isLeaving) return;
    const duration = (isSlow ? 520 : 380) * slowness;
    go.set(
      withTiming(1, { duration, easing: GOES }, (isDone) => {
        "worklet";
        if (isDone) scheduleOnRN(onGone);
      }),
    );
  }, [go, isLeaving, isSlow, slowness, onGone]);

  const opacity = useDerivedValue(() => come.get() * (1 - go.get()));
  const blur = useDerivedValue(
    () => COMING.blur * (1 - come.get()) + GOING.blur * go.get(),
  );
  const transform = useDerivedValue(() => [
    {
      scale:
        (COMING.scale + (1 - COMING.scale) * come.get()) *
        (1 + (GOING.scale - 1) * go.get()),
    },
  ]);

  return (
    <Group
      opacity={opacity}
      transform={transform}
      origin={{ x, y: y + size / 2 }}
      layer={
        <Paint>
          <Blur blur={blur} />
        </Paint>
      }
    >
      {pieces.map((piece) => (
        <Paragraph
          key={piece.x}
          paragraph={piece.paragraph}
          x={x - width / 2 + piece.x}
          y={y + piece.y}
          width={width + size}
        />
      ))}
    </Group>
  );
}
