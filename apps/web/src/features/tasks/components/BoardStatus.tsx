"use client";

import { Skeleton } from "@heroui/react";

import { GaiaButton } from "@/components/shared/GaiaButton";

const LOADING_ROWS = ["w-1/2", "w-2/3", "w-2/5", "w-3/5", "w-1/3"];

function LoadingRows() {
  return (
    <div role="status" aria-label="Loading your tasks" className="space-y-4">
      {LOADING_ROWS.map((width) => (
        <div key={width} className="flex h-7 items-center gap-3 px-2">
          <Skeleton className="size-5 rounded-full" />
          <Skeleton className={`h-4 rounded-md ${width}`} />
        </div>
      ))}
    </div>
  );
}

/** What the Tasks page says while it has no tasks to show: they load, didn't load, or none is about what was searched. */
export function BoardStatus({
  isLoading,
  onRetry,
  notFound,
}: {
  isLoading: boolean;
  /** Set when they didn't load. */
  onRetry?: () => void;
  /** The words no task mentions. */
  notFound?: string;
}) {
  if (isLoading) return <LoadingRows />;
  if (onRetry)
    return (
      <div className="flex items-center gap-3 px-2">
        <p className="text-sm leading-5 text-ink-faint">
          Your tasks didn't load.
        </p>
        <GaiaButton size="sm" variant="default-soft" onPress={onRetry}>
          Try again
        </GaiaButton>
      </div>
    );
  return notFound ? (
    <p className="px-2 text-sm leading-5 text-ink-faint">
      No task mentions "{notFound}".
    </p>
  ) : null;
}
