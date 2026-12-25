import type { UsageHistoryEntry } from "@gaia/shared/api/generated";
import { monthEngagement } from "@gaia/shared/settings";
import type { UsageSummary } from "@gaia/shared/types";
import { formatCompactNumber } from "@gaia/shared/utils";
import { View } from "react-native";
import { Text } from "@/components/card-kit/elements";
import { SettingsGroup } from "../SettingsGroup";

function Stat({
  label,
  value,
  note,
}: {
  label: string;
  value: string;
  note: string;
}) {
  return (
    <View className="flex-1">
      <SettingsGroup>
        <View accessible className="gap-0.5 px-3.5 py-2">
          <Text className="text-xs font-medium text-ink-muted">{label}</Text>
          <Text className="text-2xl font-semibold text-ink-strong">
            {value}
          </Text>
          <Text className="text-xs text-ink-muted">{note}</Text>
        </View>
      </SettingsGroup>
    </View>
  );
}

/** This month in three numbers. */
export function UsageStats({
  summary,
  history,
}: {
  summary: UsageSummary;
  history: UsageHistoryEntry[];
}) {
  const { dailyAvg, activeDays, elapsedDays } = monthEngagement(
    history,
    summary,
  );
  const ceiling = summary.budget?.per_request_token_ceiling;
  return (
    <View className="flex-row gap-3">
      <Stat
        label="Daily average"
        value={dailyAvg.toLocaleString()}
        note="messages"
      />
      <Stat
        label="Active days"
        value={String(activeDays)}
        note={`of ${elapsedDays} days`}
      />
      {ceiling ? (
        <Stat
          label="Max task"
          value={formatCompactNumber(ceiling)}
          note="tokens"
        />
      ) : null}
    </View>
  );
}
