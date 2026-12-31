import { useQuery, useQueryClient } from "@tanstack/react-query";
import { usePathname } from "next/navigation";
import { useEffect, useRef } from "react";
import { firstStepsApi } from "@/features/first-steps/api/firstStepsApi";
import {
  FIRST_STEPS_POLL_INTERVAL_MS,
  FIRST_STEPS_QUERY_KEY,
} from "@/features/first-steps/constants";
import { useIdleReady } from "@/hooks/useIdleReady";
import type {
  FirstStepStatus,
  FirstStepsResponse,
} from "@/types/features/firstStepsTypes";

interface UseFirstSteps {
  steps: FirstStepStatus[];
  doneCount: number;
  totalCount: number;
  /** False until loaded, and once every step is done. */
  isVisible: boolean;
}

/** Whether the checklist still has something to ask of the user. */
const hasOpenStep = (data: FirstStepsResponse): boolean =>
  data.steps.some((step) => !step.done);

/** Coarse app section so chat-to-chat switches don't re-poll first steps. */
const routeSection = (pathname: string): string =>
  pathname.split("/").slice(0, 2).join("/");

/**
 * The activation checklist, shared by the card and the top bar's menu through
 * one react-query cache so both show the same progress.
 *
 * Freshness comes from three places (section change, surface mount, and a slow
 * poll while a step is open) since window-focus refetching is off globally.
 */
export function useFirstSteps(): UseFirstSteps {
  const qc = useQueryClient();
  const pathname = usePathname();
  const section = routeSection(pathname);
  const idleReady = useIdleReady();

  const { data } = useQuery({
    queryKey: FIRST_STEPS_QUERY_KEY,
    queryFn: firstStepsApi.fetch,
    enabled: idleReady,
    staleTime: 15_000,
    refetchInterval: ({ state }) =>
      state.data && hasOpenStep(state.data)
        ? FIRST_STEPS_POLL_INTERVAL_MS
        : false,
  });

  const hasOpen = data !== undefined && hasOpenStep(data);
  const prevSectionRef = useRef(section);
  useEffect(() => {
    if (prevSectionRef.current === section) return;
    prevSectionRef.current = section;
    if (!hasOpen) return;
    qc.invalidateQueries({ queryKey: FIRST_STEPS_QUERY_KEY });
  }, [section, hasOpen, qc]);

  const steps = data?.steps ?? [];

  return {
    steps,
    doneCount: steps.filter((step) => step.done).length,
    totalCount: steps.length,
    isVisible: hasOpen,
  };
}
