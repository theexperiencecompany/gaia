import {
  type Period,
  type ToolUsageRow,
  toolUsageRows,
} from "@gaia/shared/settings";
import type { UsageSummary } from "@gaia/shared/types";
import { useState } from "react";
import { Pressable, View } from "react-native";
import { Text } from "@/components/card-kit/elements";
import { cn } from "@/lib/utils";
import { useColors } from "@/ui/theme";
import { usageColor } from "../../usage-color";
import { Segments } from "../Segments";
import { SettingsGroup } from "../SettingsGroup";
import { SettingsRow } from "../SettingsRow";

const TOOLS_SHOWN = 8;

const PERIODS = [
  { key: "day", label: "Today" },
  { key: "month", label: "Month" },
] as const satisfies { key: Period; label: string }[];

function ToolRow({ feature, usage }: ToolUsageRow) {
  const colors = useColors();
  const [isOpen, setIsOpen] = useState(false);
  const { used, limit, percentage } = usage;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ expanded: isOpen }}
      onPress={() => setIsOpen(!isOpen)}
      className="gap-2 px-4 py-3 active:bg-tint"
    >
      <View className="flex-row items-center justify-between gap-3">
        <Text className="flex-1 text-base">{feature.title}</Text>
        {/* Over the limit is real (a plan change, a job on its own), so it is marked. */}
        <Text
          className={cn(
            "text-sm",
            used > limit ? "text-danger" : "text-ink-muted",
          )}
        >
          {`${used.toLocaleString()} of ${limit.toLocaleString()}`}
        </Text>
      </View>
      <View className="h-1.5 overflow-hidden rounded-full bg-control">
        <View
          className="h-full rounded-full"
          style={{
            width: `${Math.min(100, percentage)}%`,
            backgroundColor: usageColor(percentage, colors),
          }}
        />
      </View>
      {isOpen ? (
        <Text className="text-sm text-ink-muted">{feature.description}</Text>
      ) : null}
    </Pressable>
  );
}

/** What each tool has used of its limit, the fullest first. */
export function ToolUsage({ summary }: { summary: UsageSummary }) {
  const [period, setPeriod] = useState<Period>("day");
  const [showsAll, setShowsAll] = useState(false);
  const rows = toolUsageRows(summary, period);
  const shown = showsAll ? rows : rows.slice(0, TOOLS_SHOWN);
  return (
    <SettingsGroup
      title="Tools"
      footer={rows.length > 0 ? "Tap a tool to see what it does." : undefined}
      control={
        <Segments
          label="Which limits"
          options={PERIODS}
          selected={period}
          onSelect={setPeriod}
        />
      }
    >
      {rows.length === 0 ? (
        <Text className="px-4 py-3 text-ink-muted">No tool usage yet.</Text>
      ) : null}
      {shown.map((row) => (
        <ToolRow {...row} key={row.key} />
      ))}
      {rows.length > TOOLS_SHOWN ? (
        <SettingsRow
          label={showsAll ? "Show less" : `Show all ${rows.length}`}
          onPress={() => setShowsAll(!showsAll)}
        />
      ) : null}
    </SettingsGroup>
  );
}
