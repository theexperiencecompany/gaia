import {
  allowanceWindow,
  heroStatus,
  type Period,
  usagePace,
} from "@gaia/shared/settings";
import type { UsageSummary } from "@gaia/shared/types";
import { View } from "react-native";
import { Text } from "@/components/card-kit/elements";
import { AllowanceRing } from "../AllowanceRing";
import { SettingsGroup } from "../SettingsGroup";

function Allowance({
  summary,
  period,
}: {
  summary: UsageSummary;
  period: Period;
}) {
  const { percent, resetIso } = allowanceWindow(summary, period);
  const { headline, detail } = heroStatus(period, percent, resetIso);
  const { pace, showPace, willExceed } = usagePace(percent, resetIso, period);
  return (
    <View className="flex-row items-center gap-5 px-4 py-3">
      <AllowanceRing percent={percent} pace={showPace ? pace : undefined} />
      <View className="flex-1 gap-0.5">
        <Text className="text-sm text-ink-muted">
          {period === "day" ? "Today" : "This month"}
        </Text>
        <Text className="text-base font-semibold">{headline}</Text>
        <Text className="text-sm text-ink-muted">{detail}</Text>
        {willExceed ? (
          <Text className="text-sm text-warning">
            At this pace it runs out before then.
          </Text>
        ) : null}
      </View>
    </View>
  );
}

/** How much of today's and this month's allowance is used. */
export function Allowances({ summary }: { summary: UsageSummary }) {
  return (
    <SettingsGroup footer="Based on the AI compute your activity used. The mark on a ring is where an even pace would be.">
      <Allowance summary={summary} period="day" />
      {summary.budget?.monthly ? (
        <Allowance summary={summary} period="month" />
      ) : null}
    </SettingsGroup>
  );
}
