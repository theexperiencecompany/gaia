import type {
  PhoneFirstStep,
  PhoneFirstStepKey,
  PhoneFirstStepsResponse,
} from "@gaia/shared/api/generated";
import {
  CalendarIcon,
  Mail01Icon,
  SparklesIcon,
  Sun03Icon,
  TaskAddIcon,
} from "@/components/icons";
import type { GaiaIconComponent } from "@/components/icons/types";
import { api } from "@/lib/api";

export type FirstStep = PhoneFirstStep;

interface StepWords {
  title: string;
  line: string;
  icon: GaiaIconComponent;
}

export const FIRST_STEPS: Record<PhoneFirstStepKey, StepWords> = {
  set_up_gaia: {
    title: "Set up GAIA",
    line: "Named and dressed",
    icon: SparklesIcon,
  },
  connect_gmail: {
    title: "Connect Gmail",
    line: "So it can sort your inbox",
    icon: Mail01Icon,
  },
  hand_over_job: {
    title: "Hand over one job",
    line: "Say what, and it starts",
    icon: TaskAddIcon,
  },
  connect_calendar: {
    title: "Connect your calendar",
    line: "So it can prep your meetings",
    icon: CalendarIcon,
  },
  pick_brief_time: {
    title: "Pick when your brief comes",
    line: "Any hour that suits you",
    icon: Sun03Icon,
  },
};

/** The server ticks a step off by what was really done, on this phone or anywhere else. */
export const firstStepsQuery = {
  queryKey: ["user", "first-steps", "phone"],
  queryFn: () => api.get<PhoneFirstStepsResponse>("/user/first-steps/phone"),
};

/** The steps while one is still open; after that there is nothing to show. */
export const openSteps = (
  steps: readonly FirstStep[] | undefined,
): readonly FirstStep[] | null =>
  steps?.some(({ done }) => !done) ? steps : null;
