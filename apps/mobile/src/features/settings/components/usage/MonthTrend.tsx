import type { UsageHistoryEntry } from "@gaia/shared/api/generated";
import {
  monthTrend,
  type MonthTrend as Trend,
  type TrendPoint,
} from "@gaia/shared/settings";
import type { UsageSummary } from "@gaia/shared/types";
import { useState } from "react";
import { View } from "react-native";
import { Line, Path, Text as SvgText } from "react-native-svg";
import { Text } from "@/components/card-kit/elements";
import { fonts } from "@/ui/theme";
import { SettingsGroup } from "../SettingsGroup";
import {
  areaPath,
  linePath,
  type Point,
  usePlotColors,
} from "./chart-geometry";
import { Plot, Reading } from "./Plot";

const HEIGHT = 168;
const PAD = { top: 8, bottom: 24 };
const LABEL_SIZE = 11;

const messages = (count: number) =>
  `${Math.round(count).toLocaleString()} ${Math.round(count) === 1 ? "message" : "messages"}`;

/** The run of days that have this kind of count, as places on the chart. */
function pointsOf(
  rows: readonly TrendPoint[],
  kind: "actual" | "projected",
  place: (dom: number, value: number) => Point,
): Point[] {
  return rows.flatMap((row) => {
    const value = row[kind];
    return value === null ? [] : [place(row.dom, value)];
  });
}

interface DrawingProps {
  trend: Trend;
  width: number;
  picked: TrendPoint | null;
}

function Drawing({ trend, width, picked }: DrawingProps) {
  const colors = usePlotColors();
  const { rows, yMax, limit, showLimit, monthName } = trend;
  const first = rows[0].dom;
  const last = rows[rows.length - 1].dom;
  const base = HEIGHT - PAD.bottom;
  const y = (value: number) => base - ((base - PAD.top) * value) / yMax;
  const x = (dom: number) => ((dom - first) / (last - first || 1)) * width;
  const place = (dom: number, value: number) => ({ x: x(dom), y: y(value) });
  const actual = pointsOf(rows, "actual", place);
  const label = {
    y: HEIGHT - 6,
    fontSize: LABEL_SIZE,
    fontFamily: fonts.regular,
    fill: colors.faint,
  };
  return (
    <>
      <Path
        d={areaPath(actual, base)}
        fill={colors.success}
        fillOpacity={0.15}
      />
      {showLimit ? (
        <>
          <Line
            x1={0}
            x2={width}
            y1={y(limit)}
            y2={y(limit)}
            stroke={colors.faint}
            strokeDasharray="4 4"
          />
          <SvgText {...label} x={width} y={y(limit) - 5} textAnchor="end">
            {`${limit.toLocaleString()} limit`}
          </SvgText>
        </>
      ) : null}
      <Path
        d={linePath(pointsOf(rows, "projected", place))}
        stroke={colors.warning}
        strokeWidth={2}
        strokeDasharray="4 5"
        fill="none"
      />
      <Path
        d={linePath(actual)}
        stroke={colors.success}
        strokeWidth={2.5}
        strokeLinejoin="round"
        strokeLinecap="round"
        fill="none"
      />
      {picked ? (
        <Line
          x1={x(picked.dom)}
          x2={x(picked.dom)}
          y1={PAD.top}
          y2={base}
          stroke={colors.faint}
        />
      ) : null}
      <SvgText {...label} x={0}>{`${monthName} ${first}`}</SvgText>
      {last > first ? (
        <SvgText {...label} x={width} textAnchor="end">
          {`${monthName} ${last}`}
        </SvgText>
      ) : null}
    </>
  );
}

/** What the line says as a whole: where it is now, and where it is heading. */
function wholeReading({ rows, monthName, runOutDom, daysLeft }: Trend) {
  const now = rows.filter(({ actual }) => actual !== null).at(-1);
  const end = rows[rows.length - 1];
  const value = messages(now?.actual ?? 0);
  if (runOutDom)
    return {
      value,
      note: `On track to run out ${monthName} ${runOutDom}, in ${daysLeft} ${daysLeft === 1 ? "day" : "days"}`,
    };
  return {
    value,
    note:
      end.projected === null || end === now
        ? "so far this month"
        : `so far. At this pace, about ${Math.round(end.projected).toLocaleString()} by ${monthName} ${end.dom}.`,
  };
}

/** The month's messages adding up, and where they lead at this pace. */
export function MonthTrend({
  summary,
  history,
}: {
  summary: UsageSummary;
  history: UsageHistoryEntry[];
}) {
  const [picked, setPicked] = useState<number | null>(null);
  const trend = monthTrend(history, summary);
  if (!trend) return null;
  const { rows, monthName, isEmpty } = trend;
  const first = rows[0].dom;
  const row =
    picked === null
      ? null
      : (rows.filter(({ dom }) => dom <= first + picked).at(-1) ?? rows[0]);
  const reading = row
    ? {
        value: messages(row.actual ?? row.projected ?? 0),
        note: `${row.actual === null ? "expected by" : "by"} ${monthName} ${row.dom}`,
      }
    : wholeReading(trend);
  return (
    <SettingsGroup title="Usage this month">
      {isEmpty ? (
        <Text className="px-4 py-3 text-ink-muted">
          {`Nothing used yet this ${monthName}. Your trend will appear here.`}
        </Text>
      ) : (
        <View className="gap-3 px-4 py-3">
          <Reading {...reading} />
          <Plot
            height={HEIGHT}
            label={`${reading.value} ${reading.note}`}
            places={rows[rows.length - 1].dom - first + 1}
            picked={picked}
            onPick={setPicked}
          >
            {(width) => <Drawing trend={trend} width={width} picked={row} />}
          </Plot>
        </View>
      )}
    </SettingsGroup>
  );
}
