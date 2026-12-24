"use client";

import { Accordion, Skeleton } from "@heroui/react";
import { BookOpen01Icon, Calendar01Icon } from "@icons";
import type { MemoryEpisode } from "@shared/api/generated";
import { toneVariants } from "@shared/cards/tone";
import { addDays, format, isToday, parseISO, subDays } from "date-fns";
import { type ReactNode, useEffect, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronLeft, ChevronRight } from "@/components/shared/icons";
import { memoryApi } from "@/features/memory/api/memoryApi";
import { MemoryEmptyState } from "@/features/memory/components/MemoryEmptyState";
import { JOURNAL_RANGE_DAYS } from "@/features/memory/constants";

const ISO_DATE_FORMAT = "yyyy-MM-dd";

export function MemoryTimeline() {
  const [rangeEnd, setRangeEnd] = useState(() => new Date());
  const [episodes, setEpisodes] = useState<MemoryEpisode[]>([]);
  const [loading, setLoading] = useState(true);

  const rangeStart = subDays(rangeEnd, JOURNAL_RANGE_DAYS - 1);
  const atToday = isToday(rangeEnd);

  useEffect(() => {
    let mounted = true;
    const fetchEpisodes = async () => {
      setLoading(true);
      try {
        const response = await memoryApi.getEpisodes(
          format(subDays(rangeEnd, JOURNAL_RANGE_DAYS - 1), ISO_DATE_FORMAT),
          format(rangeEnd, ISO_DATE_FORMAT),
        );
        if (mounted) {
          setEpisodes(
            [...(response.episodes ?? [])].sort((a, b) =>
              b.date.localeCompare(a.date),
            ),
          );
        }
      } catch {
        if (mounted) setEpisodes([]);
      } finally {
        if (mounted) setLoading(false);
      }
    };
    void fetchEpisodes();
    return () => {
      mounted = false;
    };
  }, [rangeEnd]);

  const defaultExpandedKeys = episodes.length > 0 ? [episodes[0].date] : [];

  let timelineContent: ReactNode;
  if (loading) {
    timelineContent = (
      <div className="space-y-3">
        <Skeleton className="h-28 w-full rounded-2xl" />
        <Skeleton className="h-28 w-full rounded-2xl" />
      </div>
    );
  } else if (episodes.length === 0) {
    timelineContent = (
      <MemoryEmptyState
        icon={BookOpen01Icon}
        title="No journal entries in this range"
        description="GAIA writes a short journal line for each conversation. Days fill in as you talk."
      />
    );
  } else {
    timelineContent = (
      <Accordion
        defaultExpandedKeys={defaultExpandedKeys}
        allowsMultipleExpanded
        variant="surface"
      >
        {episodes.map((episode) => {
          const date = parseISO(episode.date);
          const hasContent = episode.summary || episode.entries.length > 0;

          return (
            <Accordion.Item
              key={episode.date}
              id={episode.date}
              isDisabled={!hasContent}
            >
              <Accordion.Heading>
                <Accordion.Trigger>
                  <div className="flex items-center gap-2">
                    <Calendar01Icon className="size-4 shrink-0 text-ink-faint" />
                    <span className="text-sm font-medium text-ink-strong">
                      {format(date, "EEEE, MMM d")}
                    </span>
                    {isToday(date) && (
                      <span className="text-xs text-accent">Today</span>
                    )}
                  </div>
                  <Accordion.Indicator
                    className={toneVariants({ tone: "faint" })}
                  />
                </Accordion.Trigger>
              </Accordion.Heading>
              <Accordion.Panel>
                <div className="pb-4">
                  {episode.summary && (
                    <p className="text-sm text-ink-muted">{episode.summary}</p>
                  )}

                  {episode.entries.length > 0 && (
                    <div className="mt-2 space-y-1.5">
                      {episode.entries.map((entry) => (
                        <div
                          key={`${entry.time}-${entry.text}`}
                          className="flex items-baseline gap-3"
                        >
                          <span className="shrink-0 text-xs tabular-nums text-ink-faint">
                            {entry.time}
                          </span>
                          <p className="text-sm text-ink-body">{entry.text}</p>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </Accordion.Panel>
            </Accordion.Item>
          );
        })}
      </Accordion>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <p className="text-sm text-ink-muted">
          {format(rangeStart, "MMM d")} to {format(rangeEnd, "MMM d, yyyy")}
        </p>
        <div className="flex gap-1">
          <GaiaButton
            isIconOnly
            size="sm"
            shape="md"
            variant="default-soft"
            aria-label="Previous two weeks"
            onPress={() => setRangeEnd(subDays(rangeEnd, JOURNAL_RANGE_DAYS))}
          >
            <ChevronLeft className="size-4" />
          </GaiaButton>
          <GaiaButton
            isIconOnly
            size="sm"
            shape="md"
            variant="default-soft"
            aria-label="Next two weeks"
            isDisabled={atToday}
            onPress={() => {
              const next = addDays(rangeEnd, JOURNAL_RANGE_DAYS);
              setRangeEnd(next > new Date() ? new Date() : next);
            }}
          >
            <ChevronRight className="size-4" />
          </GaiaButton>
        </div>
      </div>

      {timelineContent}
    </div>
  );
}
