import {
  Blur,
  Group,
  Paint,
  Paragraph,
  type SkTypefaceFontProvider,
} from "@shopify/react-native-skia";
import { useEffect, useMemo, useState } from "react";
import {
  Easing,
  useDerivedValue,
  useSharedValue,
  withDelay,
  withTiming,
} from "react-native-reanimated";
import { scheduleOnRN } from "react-native-worklets";
import { setLine } from "../lib/title-line";

const COMES = Easing.bezier(0.2, 0, 0, 1);
const GOES = Easing.bezier(0.4, 0, 0.6, 1);
const COMING = { blur: 18, scale: 1.06 };
const GOING = { blur: 16, scale: 0.95 };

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

  // It comes once, the way it was told to then. No useEffectEvent: Skia's own renderer lacks it.
  const [arrival] = useState({ wait, isSlow, slowness });
  useEffect(() => {
    if (arrival.wait === null) return;
    const duration = (arrival.isSlow ? 1000 : 680) * arrival.slowness;
    come.set(
      withDelay(
        arrival.wait * arrival.slowness,
        withTiming(1, { duration, easing: COMES }),
      ),
    );
  }, [arrival, come]);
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
