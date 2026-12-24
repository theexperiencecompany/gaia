import {
  activityShareText,
  HEATMAP_LEVELS,
  type HeatmapCell,
  type HeatmapLevel,
  heatmapLevel,
  heatmapWeeks,
  monthAbove,
} from "@gaia/shared/settings";
import type { UsageActivity } from "@gaia/shared/types";
import { formatCompactNumber } from "@gaia/shared/utils";
import { useRef, useState } from "react";
import {
  type GestureResponderEvent,
  Pressable,
  ScrollView,
  Share,
  View,
} from "react-native";
import Svg, { Path, Rect, Text as SvgText } from "react-native-svg";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { Fire02Icon, Share08Icon } from "@/components/icons";
import { webUrl } from "@/lib/constants";
import { haptics } from "@/ui/haptics";
import { fonts } from "@/ui/theme";
import { SettingsGroup } from "../SettingsGroup";
import { usePlotColors } from "./chart-geometry";

const CELL = 14;
const STEP = 17;
const CORNER = 3;
const MONTHS_HEIGHT = 18;
const EDGE = 16;

/** How strong each level is drawn: a day with nothing in the ink's own faint tint, the rest in the accent. */
const STRENGTH: Record<HeatmapLevel, number> = {
  0: 0.1,
  1: 0.3,
  2: 0.52,
  3: 0.78,
  4: 1,
};

const square = (week: number, day: number) => {
  const x = week * STEP;
  const y = MONTHS_HEIGHT + day * STEP;
  const side = CELL - 2 * CORNER;
  const arc = (dx: number, dy: number) =>
    `a${CORNER} ${CORNER} 0 0 1 ${dx} ${dy}`;
  return `M${x + CORNER} ${y}h${side}${arc(CORNER, CORNER)}v${side}${arc(-CORNER, CORNER)}h${-side}${arc(-CORNER, -CORNER)}v${-side}${arc(CORNER, -CORNER)}z`;
};

/** Every day of one level as a single shape: 365 views would be slow to scroll. */
function levelPaths(weeks: HeatmapCell[][], max: number) {
  const paths: Record<HeatmapLevel, string> = {
    0: "",
    1: "",
    2: "",
    3: "",
    4: "",
  };
  weeks.forEach((week, weekIndex) => {
    week.forEach(({ count }, dayIndex) => {
      if (count !== null)
        paths[heatmapLevel(count, max)] += square(weekIndex, dayIndex);
    });
  });
  return paths;
}

function Legend() {
  const { accent, ink } = usePlotColors();
  return (
    <View
      accessibilityElementsHidden
      importantForAccessibility="no-hide-descendants"
      className="flex-row items-center justify-end gap-1.5 px-4"
    >
      <Text className="text-xs text-ink-muted">Less</Text>
      {HEATMAP_LEVELS.map((level) => (
        <View
          key={level}
          className="size-2.5 rounded-xs"
          style={{
            backgroundColor: level === 0 ? ink : accent,
            opacity: STRENGTH[level],
          }}
        />
      ))}
      <Text className="text-xs text-ink-muted">More</Text>
    </View>
  );
}

const share = (activity: UsageActivity) =>
  void Share.share({ message: `${activityShareText(activity)} ${webUrl("")}` });

/** A year of days, the busier the brighter; it opens on the latest and a tap reads one. */
export function YearHeatmap({ activity }: { activity: UsageActivity }) {
  const colors = usePlotColors();
  const scroller = useRef<ScrollView>(null);
  const [picked, setPicked] = useState<{ week: number; day: number } | null>(
    null,
  );
  const { weeks, max } = heatmapWeeks(activity);
  if (weeks.length === 0) return null;

  const width = weeks.length * STEP;
  const height = MONTHS_HEIGHT + 7 * STEP;
  const paths = levelPaths(weeks, max);
  const cell = picked && weeks[picked.week]?.[picked.day];
  // The first week is mostly the month before: its name would run into the next one's.
  const months = weeks.map((_, week) =>
    week === 0 && monthAbove(weeks, 1) ? "" : monthAbove(weeks, week),
  );
  const pick = ({ nativeEvent }: GestureResponderEvent) => {
    const week = Math.floor(nativeEvent.locationX / STEP);
    const day = Math.floor((nativeEvent.locationY - MONTHS_HEIGHT) / STEP);
    if (!weeks[week]?.[day]?.label) return;
    haptics.selection();
    setPicked({ week, day });
  };

  return (
    <SettingsGroup
      title="GAIA's activity"
      control={
        <Button
          isIconOnly
          size="sm"
          shape="pill"
          variant="ghost"
          aria-label="Share your activity"
          onPress={() => share(activity)}
        >
          <Share08Icon className="size-4 text-ink-muted" />
        </Button>
      }
    >
      <View className="gap-3 py-3">
        <View className="min-h-6 flex-row items-center justify-between gap-3 px-4">
          <Text className="shrink text-sm text-ink-body">
            {cell
              ? cell.label
              : `${formatCompactNumber(activity.total)} actions in the last year`}
          </Text>
          {/* The day being read takes the whole line. */}
          {activity.streak > 0 && !cell ? (
            <View
              accessible
              className="flex-row items-center gap-1 rounded-full bg-tag-orange-soft px-2 py-0.5"
            >
              <Fire02Icon className="size-3.5 text-tag-orange" />
              <Text className="text-xs font-medium text-tag-orange">
                {`${activity.streak}-day streak`}
              </Text>
            </View>
          ) : null}
        </View>
        <ScrollView
          ref={scroller}
          horizontal
          showsHorizontalScrollIndicator={false}
          contentContainerStyle={{ paddingHorizontal: EDGE }}
          onContentSizeChange={() =>
            scroller.current?.scrollToEnd({ animated: false })
          }
        >
          <Pressable
            testID="usage-heatmap"
            accessibilityRole="image"
            accessibilityLabel={`${activity.total} actions in the last year`}
            onPress={pick}
          >
            <View pointerEvents="none">
              <Svg width={width} height={height}>
                {months.map((month, week) =>
                  month ? (
                    <SvgText
                      key={weeks[week][0].date}
                      x={week * STEP}
                      y={10}
                      fontSize={11}
                      fontFamily={fonts.regular}
                      fill={colors.faint}
                    >
                      {month}
                    </SvgText>
                  ) : null,
                )}
                {HEATMAP_LEVELS.map((level) => (
                  <Path
                    key={level}
                    d={paths[level]}
                    fill={level === 0 ? colors.ink : colors.accent}
                    fillOpacity={STRENGTH[level]}
                  />
                ))}
                {picked ? (
                  <Rect
                    x={picked.week * STEP}
                    y={MONTHS_HEIGHT + picked.day * STEP}
                    width={CELL}
                    height={CELL}
                    rx={CORNER}
                    stroke={colors.ink}
                    strokeWidth={1.5}
                    fill="none"
                  />
                ) : null}
              </Svg>
            </View>
          </Pressable>
        </ScrollView>
        <Legend />
      </View>
    </SettingsGroup>
  );
}
