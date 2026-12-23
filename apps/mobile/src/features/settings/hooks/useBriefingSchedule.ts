import {
  BRIEFS_OFF,
  type BriefsOffBlock,
  briefingScheduleMutation,
  isScheduleChanged,
  type ScheduleChange,
  settingsKeys,
  withScheduleChange,
} from "@gaia/shared/settings";
import type { BriefFreeDelivery } from "@gaia/shared/workflows";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner-native";
import { briefingApi } from "../settings-api";

/** The daily brief and weekly digest, saved on every change. */
export function useBriefingSchedule() {
  const cache = useQueryClient();
  const {
    data: schedule,
    isError,
    refetch,
  } = useQuery({
    queryKey: settingsKeys.briefingSchedule,
    queryFn: briefingApi.fetchSchedule,
  });
  const [block, setBlock] = useState<BriefsOffBlock | null>(null);
  const { mutate, isPending } = useMutation(
    briefingScheduleMutation({
      api: briefingApi,
      cache,
      onError: (message) => toast.error(message),
      onBlock: setBlock,
    }),
  );
  return {
    schedule,
    isError,
    refetch,
    isSaving: isPending,
    update: (change: ScheduleChange) => {
      if (!schedule) return;
      const next = withScheduleChange(schedule, change);
      if (isScheduleChanged(next, schedule)) mutate({ next });
    },
    /** What stopped briefs turning off: the workflows whose results they carry. */
    block,
    keepBriefs: () => setBlock(null),
    turnOff: (deliveries: Record<string, BriefFreeDelivery>) => {
      if (schedule)
        mutate({ next: withScheduleChange(schedule, BRIEFS_OFF), deliveries });
    },
  };
}
