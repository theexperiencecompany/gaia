"use client";

import type { BriefFreeDelivery } from "@gaia/shared";
import type { BriefingScheduleState } from "@gaia/shared/api/generated";
import {
  BRIEFS_OFF,
  type BriefsOffBlock,
  briefingScheduleMutation,
  isScheduleChanged,
  type ScheduleChange,
  withScheduleChange,
} from "@shared/settings";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import {
  briefingApi,
  briefingScheduleQuery,
} from "@/features/briefing/api/briefingApi";
import { toast } from "@/lib/toast";

interface UseBriefingScheduleSettings {
  /** null until the stored schedule loads; nothing is shown as stored before then. */
  schedule: BriefingScheduleState | null;
  /** The stored schedule could not be read. */
  loadFailed: boolean;
  refetch: () => void;
  saving: boolean;
  update: (change: ScheduleChange) => void;
  /** Set while turning the last brief off waits on a new delivery for each brief workflow. */
  briefsOffBlock: BriefsOffBlock | null;
  /** Turn both briefs off, moving each brief workflow to its chosen delivery. */
  turnOff: (deliveries: Record<string, BriefFreeDelivery>) => void;
  /** Drop the refused change and keep the schedule as stored. */
  keepBriefs: () => void;
}

/**
 * Owns the user's daily and weekly brief settings, saved whole on every change
 * and rolled back on failure. Turning the last brief off while workflows deliver
 * to the brief is refused by the API; the refusal is kept as briefsOffBlock
 * until those workflows get a new delivery.
 */
export function useBriefingScheduleSettings(): UseBriefingScheduleSettings {
  const qc = useQueryClient();
  const { data, isError, refetch } = useQuery(briefingScheduleQuery());
  const [briefsOffBlock, setBriefsOffBlock] = useState<BriefsOffBlock | null>(
    null,
  );

  const mutation = useMutation(
    briefingScheduleMutation({
      api: briefingApi,
      cache: qc,
      onError: (message) => toast.error(message),
      onBlock: setBriefsOffBlock,
    }),
  );

  const schedule = data ?? null;

  return {
    schedule,
    loadFailed: isError,
    refetch: () => void refetch(),
    saving: mutation.isPending,
    update: (change) => {
      if (!schedule) return;
      const next = withScheduleChange(schedule, change);
      if (isScheduleChanged(next, schedule)) mutation.mutate({ next });
    },
    briefsOffBlock,
    turnOff: (deliveries) => {
      if (!schedule) return;
      mutation.mutate({
        next: withScheduleChange(schedule, BRIEFS_OFF),
        deliveries,
      });
    },
    keepBriefs: () => setBriefsOffBlock(null),
  };
}
