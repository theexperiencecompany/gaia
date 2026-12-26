import type { MomentResponse } from "@gaia/shared/api/generated";
import { FIRST_JOB_PROMPT, shuffleStarterPrompts } from "@gaia/shared/chat";
import { openingFor } from "@gaia/shared/mascot/moments";
import { firstNameOf } from "@gaia/shared/utils/firstName";
import { useQuery } from "@tanstack/react-query";
import { useRouter } from "expo-router";
import { useEffect, useMemo, useState } from "react";
import { useConnectApp } from "@/features/integrations/hooks/useConnectApp";
import { accountQuery } from "@/features/settings/settings-api";
import { api } from "@/lib/api";
import { type FirstStep, firstStepsQuery, openSteps } from "./first-steps";
import type { NewChatContent } from "./useNewChat";

const momentQuery = {
  queryKey: ["user", "moment"],
  queryFn: () => api.get<MomentResponse>("/user/moment"),
};
const A_MINUTE_MS = 60_000;

/** The time, told again every minute. */
function useNow(isTicking: boolean): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    if (!isTicking) return;
    setNow(new Date());
    const timer = setInterval(() => setNow(new Date()), A_MINUTE_MS);
    return () => clearInterval(timer);
  }, [isTicking]);
  return now;
}

/** The person's own new chat: what is going on for them, what they could ask, and their first steps. */
export function useNewChatContent(
  /** A new chat is in front of them. */
  isShown: boolean,
  onSuggestion: (text: string) => void,
): NewChatContent {
  const router = useRouter();
  const connectApp = useConnectApp();
  const now = useNow(isShown);
  const { data: account } = useQuery({ ...accountQuery, enabled: isShown });
  // Without an answer it opens by the clock alone.
  const fresh = {
    enabled: isShown,
    refetchOnMount: "always",
    refetchOnWindowFocus: "always",
  } as const;
  const { data: today } = useQuery({
    ...momentQuery,
    ...fresh,
    refetchInterval: A_MINUTE_MS,
  });
  const { data: checklist, refetch: checkSteps } = useQuery({
    ...firstStepsQuery,
    ...fresh,
  });
  // Another screen may be where the step was taken.
  useEffect(() => {
    if (isShown) void checkSteps();
  }, [isShown, checkSteps]);

  const profession = account?.onboarding?.preferences?.profession;
  const usual = useMemo(() => shuffleStarterPrompts(profession), [profession]);
  const opening = openingFor(
    today?.moment,
    now,
    account && firstNameOf(account),
  );

  const onStep = (key: FirstStep["key"]) => {
    const connect = async (id: string) => {
      await connectApp({ id });
      await checkSteps();
    };
    switch (key) {
      case "set_up_gaia":
        return router.push("/wardrobe");
      case "connect_gmail":
        return void connect("gmail");
      case "connect_calendar":
        return void connect("googlecalendar");
      case "hand_over_job":
        return onSuggestion(FIRST_JOB_PROMPT);
      case "pick_brief_time":
        return router.push("/settings/briefings");
    }
  };
  const own = new Set(opening.suggestions.map(({ prompt }) => prompt));
  return {
    opening,
    suggestions: [
      ...opening.suggestions,
      ...usual.filter(({ prompt }) => !own.has(prompt)),
    ],
    steps: openSteps(checklist?.steps),
    onStep,
  };
}
