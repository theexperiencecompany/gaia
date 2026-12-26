import { type ReactNode, useState } from "react";
import { type GestureResponderEvent, View } from "react-native";
import Svg from "react-native-svg";
import { Text } from "@/components/card-kit/elements";
import { haptics } from "@/ui/haptics";

interface PlotProps {
  height: number;
  /** What it shows, for a screen reader. */
  label: string;
  /** How many places a finger can be on, left to right. */
  places: number;
  /** How far in from the left the first place starts. */
  inset?: number;
  picked: number | null;
  onPick: (place: number) => void;
  /** The drawing, once its width is known. */
  children: (width: number) => ReactNode;
}

/** A chart that says which part of it a finger is on, without holding up the page's own scrolling. */
export function Plot({
  height,
  label,
  places,
  inset = 0,
  picked,
  onPick,
  children,
}: PlotProps) {
  const [width, setWidth] = useState(0);
  const feel = ({ nativeEvent }: GestureResponderEvent) => {
    const along = (nativeEvent.locationX - inset) / (width - inset);
    const place = Math.min(places - 1, Math.max(0, Math.floor(along * places)));
    if (place === picked) return;
    haptics.selection();
    onPick(place);
  };
  return (
    <View
      accessible
      accessibilityRole="image"
      accessibilityLabel={label}
      testID="usage-plot"
      style={{ height }}
      onLayout={({ nativeEvent }) => setWidth(nativeEvent.layout.width)}
      onTouchStart={feel}
      onTouchMove={feel}
    >
      {width > 0 ? (
        // The touch must land on the box, whose own left edge it is measured from.
        <View pointerEvents="none">
          <Svg width={width} height={height}>
            {children(width)}
          </Svg>
        </View>
      ) : null}
    </View>
  );
}

/** The number a chart is about, and what it counts: the whole of it, or the day under a finger. */
export function Reading({ value, note }: { value: string; note: string }) {
  return (
    <View accessible>
      <Text
        className="text-2xl font-semibold text-ink-strong"
        style={{ fontVariant: ["tabular-nums"] }}
      >
        {value}
      </Text>
      <Text className="text-sm text-ink-muted">{note}</Text>
    </View>
  );
}
