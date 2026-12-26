import {
  USAGE_METRIC_NOTES,
  USAGE_RANGES,
  type UsageDayRow,
  type UsageMetric,
  type UsageRange,
  usageDayRows,
} from "@gaia/shared/settings";
import type { UsageActivity } from "@gaia/shared/types";
import { formatCompactNumber } from "@gaia/shared/utils";
import { useState } from "react";
import { View } from "react-native";
import { G, Line, Path, Rect, Text as SvgText } from "react-native-svg";
import { Text } from "@/components/card-kit/elements";
import { fonts, useColors } from "@/ui/theme";
import { Segments } from "../Segments";
import { SettingsGroup } from "../SettingsGroup";
import { areaPath, axisTop, linePath } from "./chart-geometry";
import { Plot, Reading } from "./Plot";
import { TokenScale } from "./TokenScale";

const HEIGHT = 168;
const PAD = { top: 10, left: 36, bottom: 24 };
const LABEL_SIZE = 11;
/** Of the room a day has, how much its bar takes, and the most it may. */
const BAR = { share: 0.7, widest: 28, corner: 4 } as const;
const FADED = 0.35;

const METRICS = [
  { key: "actions", label: "Actions" },
  { key: "tokens", label: "Tokens" },
] as const;

interface DrawingProps {
  rows: UsageDayRow[];
  metric: UsageMetric;
  /** A year of bars would each be under a point wide, so it is a line. */
  isLine: boolean;
  width: number;
  picked: number | null;
}

function Drawing({ rows, metric, isLine, width, picked }: DrawingProps) {
  const colors = useColors();
  const color = metric === "tokens" ? colors.accent : colors.success;
  const top = axisTop(Math.max(...rows.map((row) => row[metric])));
  const base = HEIGHT - PAD.bottom;
  const room = (width - PAD.left) / rows.length;
  const x = (index: number) => PAD.left + room * (index + 0.5);
  const y = (value: number) => base - ((base - PAD.top) * value) / top;
  const points = rows.map((row, index) => ({ x: x(index), y: y(row[metric]) }));
  const bar = Math.min(BAR.widest, room * BAR.share);
  const label = {
    fontSize: LABEL_SIZE,
    fontFamily: fonts.regular,
    fill: colors.textMuted,
  };
  const named = [
    { index: 0, textAnchor: "start", at: PAD.left },
    { index: Math.floor(rows.length / 2), textAnchor: "middle", at: null },
    { index: rows.length - 1, textAnchor: "end", at: width },
  ] as const;

  return (
    <>
      {[0, top / 2, top].map((value) => (
        <G key={value}>
          <Line
            x1={PAD.left}
            x2={width}
            y1={y(value)}
            y2={y(value)}
            stroke={colors.textMuted}
            strokeOpacity={0.25}
          />
          <SvgText
            {...label}
            x={PAD.left - 6}
            y={y(value) + LABEL_SIZE / 3}
            textAnchor="end"
          >
            {formatCompactNumber(value)}
          </SvgText>
        </G>
      ))}
      {isLine ? (
        <>
          <Path d={areaPath(points, base)} fill={color} fillOpacity={0.18} />
          <Path
            d={linePath(points)}
            stroke={color}
            strokeWidth={1.5}
            strokeLinejoin="round"
            fill="none"
          />
          {picked === null ? null : (
            <Line
              x1={x(picked)}
              x2={x(picked)}
              y1={PAD.top}
              y2={base}
              stroke={colors.text}
            />
          )}
        </>
      ) : (
        rows.map((row, index) =>
          row[metric] > 0 ? (
            <Rect
              key={row.key}
              x={x(index) - bar / 2}
              y={y(row[metric])}
              width={bar}
              height={base - y(row[metric])}
              rx={Math.min(BAR.corner, bar / 2)}
              fill={color}
              fillOpacity={picked === null || picked === index ? 1 : FADED}
            />
          ) : null,
        )
      )}
      {named.map(({ index, textAnchor, at }) => (
        <SvgText
          {...label}
          key={textAnchor}
          x={at ?? x(index)}
          y={HEIGHT - 6}
          textAnchor={textAnchor}
        >
          {rows[index].label}
        </SvgText>
      ))}
    </>
  );
}

/** What a day's tokens were made of. The indented ones are part of the one above. */
function TokenSplit({ row }: { row: UsageDayRow }) {
  const parts = [
    { name: "Input", value: row.input, isPart: false },
    { name: "cached", value: row.cached, isPart: true },
    { name: "Output", value: row.output, isPart: false },
    { name: "reasoning", value: row.reasoning, isPart: true },
  ].filter(({ value, isPart }) => value > 0 || !isPart);
  return (
    <View className="gap-1">
      {parts.map(({ name, value, isPart }) => (
        <View key={name} accessible className="flex-row justify-between gap-3">
          <Text
            className={
              isPart ? "pl-4 text-sm text-ink-muted" : "text-sm text-ink-body"
            }
          >
            {isPart ? `of which ${name}` : name}
          </Text>
          <Text className="text-sm text-ink-body">
            {value.toLocaleString()}
          </Text>
        </View>
      ))}
    </View>
  );
}

const counted = (count: number, metric: UsageMetric) => {
  if (metric === "tokens") return `${formatCompactNumber(count)} tokens`;
  return `${formatCompactNumber(count)} ${count === 1 ? "action" : "actions"}`;
};

/** What each day held: everything GAIA did, or the tokens it took. */
export function DayByDay({ activity }: { activity: UsageActivity }) {
  const [metric, setMetric] = useState<UsageMetric>("actions");
  const [range, setRange] = useState<UsageRange>("month");
  const [picked, setPicked] = useState<number | null>(null);
  const rows = usageDayRows(activity, range);
  const total = rows.reduce((sum, row) => sum + row[metric], 0);
  const day = picked === null ? null : (rows[picked] ?? null);
  const reading = day
    ? { value: counted(day[metric], metric), note: `on ${day.label}` }
    : { value: counted(total, metric), note: `in the last ${range}` };

  return (
    <SettingsGroup
      title="Day by day"
      footer={USAGE_METRIC_NOTES[metric]}
      control={
        <Segments
          label="What to count"
          options={METRICS}
          selected={metric}
          onSelect={setMetric}
        />
      }
    >
      <View className="gap-3 px-4 py-3">
        <Segments
          isWide
          label="How far back"
          options={USAGE_RANGES}
          selected={range}
          onSelect={(next) => {
            setRange(next);
            setPicked(null);
          }}
        />
        {total === 0 ? (
          <Text className="py-6 text-center text-ink-muted">
            {`Nothing in the last ${range}.`}
          </Text>
        ) : (
          <>
            <Reading {...reading} />
            <Plot
              height={HEIGHT}
              label={`${reading.value} ${reading.note}`}
              places={rows.length}
              picked={picked}
              onPick={setPicked}
              inset={PAD.left}
            >
              {(width) => (
                <Drawing
                  rows={rows}
                  metric={metric}
                  isLine={range === "year"}
                  width={width}
                  picked={picked}
                />
              )}
            </Plot>
            {metric === "tokens" && day ? <TokenSplit row={day} /> : null}
            {metric === "tokens" && !day ? <TokenScale tokens={total} /> : null}
          </>
        )}
      </View>
    </SettingsGroup>
  );
}
