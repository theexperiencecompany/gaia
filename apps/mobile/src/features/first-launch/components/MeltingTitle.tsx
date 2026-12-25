import { Canvas } from "@shopify/react-native-skia";
import { useState } from "react";
import { PixelRatio, StyleSheet, Text, View } from "react-native";
import { fonts } from "@/ui/theme";
import { useTitleFont } from "../lib/title-font";
import type { Title } from "../words";
import { MeltingLine } from "./MeltingLine";

/** As large as the longest line fits: 44 on most iPhones, 40 on the smallest. */
const SIZE = 46;
const LINE = 1.16;
const LARGEST_SCALE = 1.2;
/** The longest line, "dinner on Friday", in letters' own size. */
const LONGEST_EM = 8.2;
/** Room around the words for them to be out of focus in. */
const HAZE = 48;
const WAIT = { first: 160, slow: 190, quick: 130 };

interface Line {
  id: number;
  text: string;
  isSlow: boolean;
  wait: number | null;
  isLeaving: boolean;
}

interface MeltingTitleProps {
  /** Null while there is nothing to say yet. */
  title: Title | null;
  /** Whether the first title is there from the start. */
  isThere: boolean;
  width: number;
  slowness: number;
}

/** The lines of one row of the title: the one that is said, over those still going. */
function useLine(
  row: 0 | 1,
  title: Title | null,
  isThere: boolean,
): [Line[], (id: number) => void] {
  const [lines, setLines] = useState<Line[]>([]);
  const last = lines.at(-1);
  if (title && last?.text !== title.lines[row]) {
    const isSlow = title.isSlow[row];
    const first = isThere ? null : row * WAIT.first;
    setLines([
      ...lines.map((line) => ({ ...line, isSlow, isLeaving: true })),
      {
        id: (last?.id ?? 0) + 1,
        text: title.lines[row],
        isSlow,
        wait: last ? (isSlow ? WAIT.slow : WAIT.quick) : first,
        isLeaving: false,
      },
    ]);
  }
  const drop = (id: number) =>
    setLines((now) => now.filter((line) => line.id !== id));
  return [lines, drop];
}

/** Two lines at a time, always as tall, so nothing under them ever moves. */
export function MeltingTitle({
  title,
  isThere,
  width,
  slowness,
}: MeltingTitleProps) {
  const font = useTitleFont();
  const [first, dropFirst] = useLine(0, title, isThere);
  const [second, dropSecond] = useLine(1, title, isThere);
  const scale = Math.min(PixelRatio.getFontScale(), LARGEST_SCALE);
  const size = Math.min(SIZE * scale, width / LONGEST_EM);
  const height = size * LINE;

  const draw = (line: Line, y: number, drop: (id: number) => void) =>
    font && font !== "failed" ? (
      <MeltingLine
        key={line.id}
        {...line}
        size={size}
        font={font}
        x={width / 2}
        y={y}
        slowness={slowness}
        onGone={() => drop(line.id)}
      />
    ) : null;

  return (
    <View
      accessible
      accessibilityRole="header"
      accessibilityLabel={title?.lines.join(" ")}
      testID="first-launch-title"
      style={{ height: height * 2 }}
    >
      {font === "failed" && title ? (
        <Text
          allowFontScaling={false}
          style={[styles.plain, { fontSize: size, lineHeight: height }]}
        >
          {title.lines.join("\n")}
        </Text>
      ) : null}
      {font && font !== "failed" ? (
        <Canvas
          pointerEvents="none"
          style={[styles.canvas, { height: height * 2 + 2 * HAZE }]}
        >
          {first.map((line) => draw(line, HAZE, dropFirst))}
          {second.map((line) => draw(line, HAZE + height, dropSecond))}
        </Canvas>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  canvas: { position: "absolute", top: -HAZE, left: 0, right: 0 },
  plain: { color: "#ffffff", fontFamily: fonts.title, textAlign: "center" },
});
