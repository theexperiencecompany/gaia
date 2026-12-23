"use client";

import type { BriefFreeDelivery } from "@gaia/shared";
import type {
  BriefingScheduleState,
  DailyBriefSettings,
  WeeklyBriefSettings,
} from "@gaia/shared/api/generated";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import {
  type BriefsOffBlock,
  briefingApi,
  briefingKeys,
  briefingScheduleQuery,
  readBriefsOffBlock,
} from "@/features/briefing";
import { toast } from "@/lib/toast";

/** A change to one or both kinds of brief; whatever is left out stays as stored. */
export interface ScheduleChange {
  daily?: Partial<DailyBriefSettings>;
  weekly?: Partial<WeeklyBriefSettings>;
}

interface ScheduleSave {
  next: BriefingScheduleState;
  deliveries?: Record<string, BriefFreeDelivery>;
}

interface UseBriefingScheduleSettings {
  /** null until the stored schedule loads; nothing is shown as stored before then. */
  schedule: BriefingScheduleState | null;
  /** The stored schedule could not be read. */
  loadFailed: boolean;
  refetch: () => void;
  saving: boolean;
  update: (change: ScheduleChange) => void;
  /** Set while turning the last brief off waits on a new delivery for each task that reports there. */
  briefsOffBlock: BriefsOffBlock | null;
  /** Turn both briefs off, moving each task that reports there to its chosen delivery. */
  turnOff: (deliveries: Record<string, BriefFreeDelivery>) => void;
  /** Drop the refused change and keep the schedule as stored. */
  keepBriefs: () => void;
}

const SAVE_FAILED = "Couldn't save your briefing schedule.";

function withChange(
  schedule: BriefingScheduleState,
  change: ScheduleChange,
): BriefingScheduleState {
  return {
    ...schedule,
    daily: { ...schedule.daily, ...change.daily },
    weekly: { ...schedule.weekly, ...change.weekly },
  };
}

function sameSettings(a: BriefingScheduleState, b: BriefingScheduleState) {
  return (
    JSON.stringify([a.daily, a.weekly]) === JSON.stringify([b.daily, b.weekly])
  );
}

/**
 * Owns the user's daily and weekly brief settings, saved whole on every change
 * and rolled back on failure. Turning the last brief off while tasks deliver
 * to the brief is refused by the API; the refusal is kept as briefsOffBlock
 * until those tasks get a new delivery.
 */
export function useBriefingScheduleSettings(): UseBriefingScheduleSettings {
  const qc = useQueryClient();
  const { data, isError, refetch } = useQuery(briefingScheduleQuery());
  const [briefsOffBlock, setBriefsOffBlock] = useState<BriefsOffBlock | null>(
    null,
  );

  const mutation = useMutation({
    mutationFn: ({ next, deliveries }: ScheduleSave) =>
      briefingApi.updateSchedule({
        daily: next.daily,
        weekly: next.weekly,
        task_deliveries: deliveries,
      }),
    onMutate: async ({ next }) => {
      await qc.cancelQueries({ queryKey: briefingKeys.schedule });
      const previous = qc.getQueryData(briefingKeys.schedule);
      qc.setQueryData(briefingKeys.schedule, next);
      return { previous };
    },
    onSuccess: (stored) => {
      qc.setQueryData(briefingKeys.schedule, stored);
      setBriefsOffBlock(null);
    },
    onError: (error, _save, context) => {
      qc.setQueryData(briefingKeys.schedule, context?.previous);
      const block = readBriefsOffBlock(error);
      if (block) setBriefsOffBlock(block);
      else toast.error(SAVE_FAILED);
    },
  });

  const schedule = data ?? null;

  return {
    schedule,
    loadFailed: isError,
    refetch: () => void refetch(),
    saving: mutation.isPending,
    update: (change) => {
      if (!schedule) return;
      const next = withChange(schedule, change);
      if (!sameSettings(next, schedule)) mutation.mutate({ next });
    },
    briefsOffBlock,
    turnOff: (deliveries) => {
      if (!schedule) return;
      mutation.mutate({
        next: withChange(schedule, {
          daily: { enabled: false },
          weekly: { enabled: false },
        }),
        deliveries,
      });
    },
    keepBriefs: () => setBriefsOffBlock(null),
  };
}
