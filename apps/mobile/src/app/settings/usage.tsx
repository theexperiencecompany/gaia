import {
  allowanceWindow,
  heroStatus,
  type Period,
  type ToolUsageRow,
  toolUsageRows,
} from "@gaia/shared/settings";
import type { UsageSummary } from "@gaia/shared/types";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { View } from "react-native";
import { Text } from "@/components/card-kit/elements";
import { AllowanceRing } from "@/features/settings/components/AllowanceRing";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import {
  SettingsError,
  SettingsSkeleton,
} from "@/features/settings/components/SettingsStates";
import { activityQuery, usageQuery } from "@/features/settings/settings-api";
import { usageColor } from "@/features/settings/usage-color";
import { useColors } from "@/ui/theme";

const TOOLS_SHOWN = 6;

function Allowance({
  summary,
  period,
}: {
  summary: UsageSummary;
  period: Period;
}) {
  const { percent, resetIso } = allowanceWindow(summary, period);
  const { headline, detail } = heroStatus(period, percent, resetIso);
  return (
    <View className="flex-row items-center gap-5 px-4 py-3">
      <AllowanceRing percent={percent} />
      <View className="flex-1 gap-0.5">
        <Text className="text-sm text-ink-muted">
          {period === "day" ? "Today" : "This month"}
        </Text>
        <Text className="text-base font-semibold">{headline}</Text>
        <Text className="text-sm text-ink-muted">{detail}</Text>
      </View>
    </View>
  );
}

function ToolRow({ feature, usage }: ToolUsageRow) {
  const colors = useColors();
  const { used, limit, percentage } = usage;
  return (
    <View className="gap-2 px-4 py-3">
      <View className="flex-row items-center justify-between gap-3">
        <Text className="flex-1 text-base">{feature.title}</Text>
        <Text className="text-sm text-ink-muted">
          {used.toLocaleString()} of {limit.toLocaleString()}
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
    </View>
  );
}

function Tools({ summary }: { summary: UsageSummary }) {
  const [showsAll, setShowsAll] = useState(false);
  const rows = toolUsageRows(summary, "month");
  const shown = showsAll ? rows : rows.slice(0, TOOLS_SHOWN);
  if (rows.length === 0) return null;
  return (
    <SettingsGroup footer="What each tool has used this month.">
      {shown.map((row) => (
        <ToolRow {...row} key={row.key} />
      ))}
      {rows.length > TOOLS_SHOWN && (
        <SettingsRow
          label={showsAll ? "Show less" : `Show all ${rows.length}`}
          onPress={() => setShowsAll(!showsAll)}
        />
      )}
    </SettingsGroup>
  );
}

function Streak() {
  const { data } = useQuery(activityQuery);
  if (!data?.streak) return null;
  return (
    <SettingsGroup>
      <SettingsRow
        label="Streak"
        trailing={
          <Text className="text-ink-muted">
            {data.streak} {data.streak === 1 ? "day" : "days"}
          </Text>
        }
      />
    </SettingsGroup>
  );
}

export default function UsageRoute() {
  const { data, isError, refetch } = useQuery(usageQuery);
  const renderUsage = () => {
    if (data)
      return (
        <>
          <SettingsGroup>
            <Allowance summary={data} period="day" />
            {data.budget?.monthly && (
              <Allowance summary={data} period="month" />
            )}
          </SettingsGroup>
          <Streak />
          <Tools summary={data} />
        </>
      );
    return isError ? (
      <SettingsError onRetry={() => void refetch()} />
    ) : (
      <SettingsSkeleton rows={6} />
    );
  };
  return <SettingsScreen title="Usage">{renderUsage()}</SettingsScreen>;
}
