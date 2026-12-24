"use client";

import { Skeleton } from "@heroui/react";
import { surfaceVariants } from "@shared/cards/surface";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";
import {
  useUsageActivity,
  useUsageHistory,
  useUsageSummary,
} from "../hooks/useUsage";
import { UsageView } from "./usage/UsageView";

export default function UsageSettings() {
  const openUpgradeModal = useUpgradeModalStore((s) => s.openModal);
  const { data: summary, isLoading, refetch } = useUsageSummary();
  const { data: history } = useUsageHistory(30);
  const { data: activity } = useUsageActivity(365);

  if (isLoading) return <UsageSkeleton />;
  // Retries are exhausted by now (see useUsageSummary), so a missing summary is
  // a settled failure, not a slow one. Keeping the skeleton up would shimmer
  // forever with no message and no way out.
  if (!summary) return <UsageError onRetry={() => void refetch()} />;

  return (
    <UsageView
      summary={summary}
      history={history ?? []}
      activity={activity}
      onUpgrade={() =>
        openUpgradeModal(undefined, {
          dismissible: true,
          source: "settings_usage",
        })
      }
    />
  );
}

function UsageError({ onRetry }: Readonly<{ onRetry: () => void }>) {
  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        size: "lg",
        className:
          "mx-auto flex w-full max-w-2xl flex-col items-center gap-3 text-center",
      })}
    >
      <p className="text-sm font-medium text-ink">
        Couldn&apos;t load your usage
      </p>
      <p className="max-w-sm text-xs text-ink-faint">
        Your usage is still being tracked. This page just couldn&apos;t reach
        it. Try again in a moment.
      </p>
      <GaiaButton
        shape="pill"
        variant="accent-soft"
        size="sm"
        className="mt-1 font-medium"
        onPress={onRetry}
      >
        Try again
      </GaiaButton>
    </div>
  );
}

function UsageSkeleton() {
  return (
    <div className="mx-auto flex w-full max-w-2xl flex-col gap-4 pb-4">
      {/* Upgrade banner */}
      <Skeleton className="h-15.5 w-full rounded-2xl" />
      {/* Hero: gauge + copy */}
      <div
        className={surfaceVariants({
          tone: "panel",
          className: "flex items-center gap-5",
        })}
      >
        <Skeleton className="size-32 shrink-0 rounded-full" />
        <div className="flex-1">
          <Skeleton className="h-3.5 w-28 rounded-full" />
          <Skeleton className="mt-2 h-5 w-56 rounded-full" />
          <Skeleton className="mt-3 h-3 w-32 rounded-full" />
        </div>
      </div>
      {/* Stats row */}
      <div className="grid grid-cols-3 gap-3">
        {[0, 1, 2].map((i) => (
          <div key={i} className={surfaceVariants({ tone: "panel" })}>
            <Skeleton className="h-3 w-20 rounded-full" />
            <Skeleton className="mt-3 h-7 w-16 rounded-lg" />
            <Skeleton className="mt-2 h-3 w-24 rounded-full" />
          </div>
        ))}
      </div>
      {/* Monthly trend */}
      <div className={surfaceVariants({ tone: "panel" })}>
        <Skeleton className="h-4 w-44 rounded-full" />
        <Skeleton className="mt-4 aspect-[16/6] w-full rounded-xl" />
      </div>
      {/* Day-by-day + badge */}
      <div className="flex items-stretch gap-4">
        <div
          className={surfaceVariants({
            tone: "panel",
            className: "min-w-0 flex-1",
          })}
        >
          <Skeleton className="h-4 w-28 rounded-full" />
          <Skeleton className="mt-4 h-28 w-full rounded-xl" />
        </div>
        <div
          className={surfaceVariants({
            tone: "panel",
            className: "flex w-44 shrink-0 flex-col items-center",
          })}
        >
          <Skeleton className="size-28 rounded-full" />
          <Skeleton className="mt-3 h-4 w-20 rounded-full" />
        </div>
      </div>
      {/* Activity heatmap */}
      <div className={surfaceVariants({ tone: "panel" })}>
        <Skeleton className="h-4 w-64 rounded-full" />
        <Skeleton className="mt-4 h-32 w-full rounded-xl" />
      </div>
      {/* Tools */}
      <div className={surfaceVariants({ tone: "panel" })}>
        <div className="flex items-center justify-between">
          <Skeleton className="h-4 w-16 rounded-full" />
          <Skeleton className="h-6 w-28 rounded-full" />
        </div>
        <div className="mt-4 flex flex-col gap-4">
          {[0, 1, 2, 3, 4].map((i) => (
            <div key={i} className="flex items-center gap-4">
              <Skeleton className="h-3.5 w-32 shrink-0 rounded-full" />
              <Skeleton className="h-1.5 flex-1 rounded-full" />
              <Skeleton className="h-3 w-12 shrink-0 rounded-full" />
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
