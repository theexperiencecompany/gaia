import type { UsageSummary } from "@gaia/shared/types";
import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Skeleton } from "@/components/card-kit/loading";
import { useOpenPlans } from "@/features/billing/useOpenPlans";
import { useSellsPro } from "@/features/billing/usePlanOptions";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import { SettingsError } from "@/features/settings/components/SettingsStates";
import { ActivityBadge } from "@/features/settings/components/usage/ActivityBadge";
import { Allowances } from "@/features/settings/components/usage/Allowances";
import { DayByDay } from "@/features/settings/components/usage/DayByDay";
import { MonthTrend } from "@/features/settings/components/usage/MonthTrend";
import { ToolUsage } from "@/features/settings/components/usage/ToolUsage";
import { UsageStats } from "@/features/settings/components/usage/UsageStats";
import { YearHeatmap } from "@/features/settings/components/usage/YearHeatmap";
import {
  activityQuery,
  usageHistoryQuery,
  usageQuery,
} from "@/features/settings/settings-api";

/** Sold only where the server sells it: someone without Pro sees why their limits are small. */
function ProRow({ summary }: { summary: UsageSummary }) {
  const sellsPro = useSellsPro();
  const openPlans = useOpenPlans();
  if (summary.plan_type === "pro" || !sellsPro) return null;
  return (
    <SettingsGroup>
      <SettingsRow
        label="See plans"
        detail="You'll need GAIA Pro to chat."
        pushes
        onPress={() => openPlans("mobile_settings")}
      />
    </SettingsGroup>
  );
}

interface PartProps<Data> {
  query: { data: Data | undefined; isError: boolean; refetch: () => unknown };
  /** What it is, for when it does not load. */
  name: string;
  children: (data: Data) => ReactNode;
}

/** A part of the page that loads by itself, so the rest never waits for it or falls with it. */
function Part<Data>({ query, name, children }: PartProps<Data>) {
  if (query.data) return children(query.data);
  if (query.isError)
    return (
      <SettingsGroup>
        <SettingsRow
          label={`Couldn't load your ${name}`}
          detail="Tap to try again."
          onPress={() => void query.refetch()}
        />
      </SettingsGroup>
    );
  return <Skeleton className="h-56 rounded-3xl" />;
}

export default function UsageRoute() {
  const summary = useQuery(usageQuery);
  const history = useQuery(usageHistoryQuery);
  const activity = useQuery(activityQuery);

  const renderUsage = () => {
    if (!summary.data)
      return summary.isError ? (
        <SettingsError
          error={summary.error}
          onRetry={() => {
            for (const query of [summary, history, activity])
              if (query.isError) void query.refetch();
          }}
        />
      ) : (
        <>
          <Skeleton className="h-60 rounded-3xl" />
          <Skeleton className="h-24 rounded-3xl" />
          <Skeleton className="h-56 rounded-3xl" />
        </>
      );
    const usage = summary.data;
    return (
      <>
        <ProRow summary={usage} />
        <Allowances summary={usage} />
        <Part query={history} name="month">
          {(entries) => (
            <>
              <UsageStats summary={usage} history={entries} />
              <MonthTrend summary={usage} history={entries} />
            </>
          )}
        </Part>
        <Part query={activity} name="activity">
          {(year) => (
            <>
              <DayByDay activity={year} />
              <YearHeatmap activity={year} />
              <ActivityBadge tier={year.tier} />
            </>
          )}
        </Part>
        <ToolUsage summary={usage} />
      </>
    );
  };
  return (
    <SettingsScreen title="Usage" testID="usage-screen">
      {renderUsage()}
    </SettingsScreen>
  );
}
