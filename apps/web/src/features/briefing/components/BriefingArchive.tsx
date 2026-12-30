"use client";

import { Skeleton } from "@heroui/react";
import type { BriefCard } from "@shared/api/generated";
import { foldedBrief } from "@shared/cards/brief";
import { BRIEFINGS_SETTINGS_PATH } from "@shared/constants/routes";
import { formatDate } from "@shared/utils";
import {
  endOfWeek,
  isSameWeek,
  isSameYear,
  parseISO,
  startOfWeek,
  subWeeks,
} from "date-fns";
import { useMemo } from "react";
import { EmptyState } from "@/components/shared/EmptyState";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { LoadError } from "@/components/shared/LoadError";
import { cn } from "@/lib/utils";
import { useBriefingsQuery } from "../hooks/useBriefingsQuery";
import { BriefingFold } from "./BriefingFold";
import { FoldedBriefCard } from "./FoldedBriefCard";

const WEEK_OPTIONS = { weekStartsOn: 1 } as const;
/** The page is an @container; columns follow its width, as on the workflows page. */
const GRID_CLASSES =
  "grid grid-cols-2 gap-3 @3xl:grid-cols-3 @5xl:grid-cols-4 @7xl:grid-cols-5";
const SKELETON_KEYS = ["first", "second", "third", "fourth"];

export interface BriefingArchiveProps {
  className?: string;
}

interface WeekGroup {
  start: Date;
  briefings: BriefCard[];
}

/** Briefs bucketed by Monday-start week, newest week first; the weekly recap leads its week. */
function groupByWeek(briefings: BriefCard[]): WeekGroup[] {
  const groups = new Map<number, WeekGroup>();
  for (const briefing of briefings) {
    const start = startOfWeek(parseISO(briefing.date), WEEK_OPTIONS);
    const group = groups.get(start.getTime()) ?? { start, briefings: [] };
    group.briefings.push(briefing);
    groups.set(start.getTime(), group);
  }
  return [...groups.values()].map((group) => ({
    ...group,
    briefings: [...group.briefings].sort(
      (a, b) => Number(b.kind === "weekly") - Number(a.kind === "weekly"),
    ),
  }));
}

function weekTitle(start: Date, now: Date): string | null {
  if (isSameWeek(start, now, WEEK_OPTIONS)) return "This week";
  if (isSameWeek(start, subWeeks(now, 1), WEEK_OPTIONS)) return "Last week";
  return null;
}

function weekRange(start: Date, now: Date): string {
  const end = endOfWeek(start, WEEK_OPTIONS);
  const range = `${formatDate(start, "short")} – ${formatDate(end, "short")}`;
  return isSameYear(end, now) ? range : `${range}, ${end.getFullYear()}`;
}

/** Pinned while its week scrolls by, so the reader always knows which week they are in. */
function WeekHeader({ start }: Readonly<{ start: Date }>) {
  const now = new Date();
  const range = weekRange(start, now);
  const title = weekTitle(start, now);
  return (
    <header className="sticky top-0 z-10 flex items-baseline gap-3 bg-page py-3">
      <h2 className="text-base font-medium text-ink">{title ?? range}</h2>
      {title && <span className="text-xs text-ink-faint">{range}</span>}
    </header>
  );
}

/** No brief has arrived yet: what this page will hold, and where to set when they come. */
function ArchiveEmpty() {
  return (
    <EmptyState
      pose="coffee"
      title="No briefs yet"
      description="Every brief GAIA sends you is kept here by week, ready to open again."
      surface="panel"
    >
      <LinkButton
        href={BRIEFINGS_SETTINGS_PATH}
        size="sm"
        variant="default-soft"
      >
        Set your brief schedule
      </LinkButton>
    </EmptyState>
  );
}

/**
 * Every brief as the same folded card, titled only, grouped by week, newest first, the
 * weekly recap leading its week; each unfolds above the page.
 */
export function BriefingArchive({ className }: Readonly<BriefingArchiveProps>) {
  const {
    data,
    isLoading,
    isError,
    refetch,
    hasNextPage,
    fetchNextPage,
    isFetchingNextPage,
  } = useBriefingsQuery();
  const briefings = useMemo(
    () => data?.pages.flatMap((page) => page.briefings),
    [data],
  );
  const weekGroups = useMemo(
    () => (briefings && briefings.length > 0 ? groupByWeek(briefings) : []),
    [briefings],
  );

  if (isLoading) {
    return (
      <div className={cn(GRID_CLASSES, className)}>
        {SKELETON_KEYS.map((key) => (
          <Skeleton key={key} className="aspect-[4/5] w-full rounded-2xl" />
        ))}
      </div>
    );
  }

  if (isError) {
    return (
      <LoadError
        layout="inline"
        title="Couldn't load your briefings."
        onRetry={() => void refetch()}
      />
    );
  }

  if (weekGroups.length === 0) {
    return <ArchiveEmpty />;
  }

  return (
    <div className={cn("flex flex-col gap-10", className)}>
      {weekGroups.map((group) => (
        <section key={group.start.getTime()}>
          <WeekHeader start={group.start} />
          <ul className={GRID_CLASSES}>
            {group.briefings.map((briefing) => {
              const brief = foldedBrief(briefing);
              return (
                <li key={briefing.briefing_id}>
                  <BriefingFold brief={brief} briefingId={briefing.briefing_id}>
                    {(trigger) => (
                      <FoldedBriefCard
                        brief={brief}
                        showsWaiting={false}
                        trigger={trigger}
                      />
                    )}
                  </BriefingFold>
                </li>
              );
            })}
          </ul>
        </section>
      ))}
      {hasNextPage && (
        <GaiaButton
          size="sm"
          variant="default-soft"
          className="self-center"
          isPending={isFetchingNextPage}
          onPress={() => void fetchNextPage()}
        >
          Show older briefs
        </GaiaButton>
      )}
    </div>
  );
}
