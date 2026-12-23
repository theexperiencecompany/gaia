import type { ChartData } from "@gaia/shared/chat";
import { useState } from "react";
import { View } from "react-native";
import Svg, { Line, Path, Rect, Text as SvgText } from "react-native-svg";
import { useResolveClassNames } from "uniwind";
import { Text } from "./elements";

const HEIGHT = 220;
const PAD = { top: 12, right: 8, bottom: 24, left: 40 };
const GRID_STEPS = [0, 0.25, 0.5, 0.75, 1];
const MAX_AXIS_LABELS = 5;
const LABEL_LENGTH = 9;
const PIE_RADIUS = 80;
/** Slices share the accent and step down in strength, as web's one-colour pie does with its outlines. */
const PIE_FADE = 0.75;

const compact = (value: number) =>
  Intl.NumberFormat("en", {
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(value);

const shortened = (label: string) =>
  label.length > LABEL_LENGTH ? `${label.slice(0, LABEL_LENGTH - 1)}…` : label;

interface PlotProps {
  data: ChartData;
  width: number;
  accent: string;
  muted: string;
}

function AxisPlot({ data, width, accent, muted }: PlotProps) {
  const { elements, type } = data;
  const values = elements.map((element) => element.value);
  const low = Math.min(0, ...values);
  const span = Math.max(...values, 0) - low || 1;
  const plotWidth = width - PAD.left - PAD.right;
  const plotHeight = HEIGHT - PAD.top - PAD.bottom;
  const slot = plotWidth / elements.length;
  const x = (index: number) => PAD.left + slot * (index + 0.5);
  const y = (value: number) =>
    PAD.top + plotHeight * (1 - (value - low) / span);
  const labelEvery = Math.ceil(elements.length / MAX_AXIS_LABELS);

  return (
    <Svg width={width} height={HEIGHT}>
      {GRID_STEPS.map((step) => {
        const value = low + span * step;
        return [
          <Line
            key={`line-${step}`}
            x1={PAD.left}
            x2={width - PAD.right}
            y1={y(value)}
            y2={y(value)}
            stroke={muted}
            strokeOpacity={0.25}
            strokeDasharray="3 3"
          />,
          <SvgText
            key={`value-${step}`}
            x={PAD.left - 6}
            y={y(value) + 3}
            fontSize={10}
            fill={muted}
            textAnchor="end"
          >
            {compact(value)}
          </SvgText>,
        ];
      })}
      {type === "line" ? (
        <Path
          d={values
            .map((value, i) => `${i ? "L" : "M"}${x(i)} ${y(value)}`)
            .join("")}
          stroke={accent}
          strokeWidth={2}
          fill="none"
        />
      ) : (
        elements.map(({ label, value }, i) => (
          <Rect
            key={label}
            x={x(i) - slot * 0.4}
            width={slot * 0.8}
            y={Math.min(y(value), y(0))}
            height={Math.abs(y(value) - y(0))}
            fill={accent}
          />
        ))
      )}
      {elements.map(({ label }, i) =>
        i % labelEvery === 0 ? (
          <SvgText
            key={label}
            x={x(i)}
            y={HEIGHT - 8}
            fontSize={10}
            fill={muted}
            textAnchor="middle"
          >
            {shortened(label)}
          </SvgText>
        ) : null,
      )}
    </Svg>
  );
}

function PiePlot({ data, width, accent }: PlotProps) {
  const total = data.elements.reduce((sum, { value }) => sum + value, 0) || 1;
  const point = (share: number) => {
    const angle = 2 * Math.PI * share - Math.PI / 2;
    return `${width / 2 + PIE_RADIUS * Math.cos(angle)} ${HEIGHT / 2 + PIE_RADIUS * Math.sin(angle)}`;
  };
  // An arc that ends where it starts draws nothing, so a whole pie stops just short.
  const shares = data.elements.map(({ value }) =>
    Math.min(value / total, 0.9999),
  );
  const startOf = (slice: number) =>
    shares.slice(0, slice).reduce((sum, share) => sum + share, 0);
  return (
    <Svg width={width} height={HEIGHT}>
      {data.elements.map(({ label }, i) => {
        const share = shares[i];
        const from = startOf(i);
        return (
          <Path
            key={label}
            d={`M${width / 2} ${HEIGHT / 2}L${point(from)}A${PIE_RADIUS} ${PIE_RADIUS} 0 ${share > 0.5 ? 1 : 0} 1 ${point(from + share)}Z`}
            fill={accent}
            fillOpacity={PIE_FADE ** i}
          />
        );
      })}
    </Svg>
  );
}

const PLOTS: Record<string, typeof AxisPlot | undefined> = {
  bar: AxisPlot,
  line: AxisPlot,
  pie: PiePlot,
};

export function Chart({ data }: { data: ChartData }) {
  const [width, setWidth] = useState(0);
  const accent = useResolveClassNames("text-accent").color as string;
  const muted = useResolveClassNames("text-ink-faint").color as string;
  const Plot = PLOTS[data.type];
  if (!Plot)
    return <Text className="text-ink-faint">Unsupported chart type</Text>;
  return (
    <View
      style={{ height: HEIGHT }}
      onLayout={(event) => setWidth(event.nativeEvent.layout.width)}
    >
      {width > 0 && (
        <Plot data={data} width={width} accent={accent} muted={muted} />
      )}
    </View>
  );
}
