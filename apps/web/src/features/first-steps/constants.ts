import {
  CalendarIcon,
  Mail01Icon,
  SparklesIcon,
  Sun03Icon,
  TaskAddIcon,
} from "@icons";
import { FIRST_JOB_PROMPT } from "@shared/chat";
import type { Transition } from "motion/react";
import type React from "react";
import type { FirstStepKey } from "@/types/features/firstStepsTypes";

export const FIRST_STEPS_QUERY_KEY = ["first-steps"] as const;

/** Slow poll that runs only while the checklist is still open, so a step
 * completed in another tab or on a bot shows up without a reload. */
export const FIRST_STEPS_POLL_INTERVAL_MS = 60_000;

/** Route trees where the floating widget must stay hidden: the onboarding
 * wizard, the dashboard (which shows the full-width card), and settings, whose
 * full-width rows would sit under the panel. */
export const FIRST_STEPS_WIDGET_HIDDEN_ROUTES: readonly string[] = [
  "/onboarding",
  "/dashboard",
  "/settings",
];

/** Under 300ms and ease-out, per the house animation rules. Shared by the
 * chevron, the collapse and the rows so all three move as one gesture. */
export const FIRST_STEPS_TRANSITION: Transition = {
  duration: 0.2,
  ease: [0.25, 1, 0.5, 1],
};

/** Small enough to read as one motion rather than five. */
export const FIRST_STEPS_ROW_STAGGER_SECONDS = 0.03;

export type FirstStepAction =
  | { kind: "chat"; prompt: string }
  | { kind: "navigate"; href: string };

export interface FirstStepDefinition {
  label: string;
  /** One line, always — every surface truncates rather than wraps. */
  description: string;
  icon: React.ComponentType<React.SVGProps<SVGSVGElement>>;
  action: FirstStepAction;
}

export const FIRST_STEP_DEFINITIONS: Record<FirstStepKey, FirstStepDefinition> =
  {
    set_up_gaia: {
      label: "Set up GAIA",
      description: "Named and dressed",
      icon: SparklesIcon,
      action: { kind: "navigate", href: "/settings/gaia" },
    },
    connect_gmail: {
      label: "Connect Gmail",
      description: "So it can sort your inbox",
      icon: Mail01Icon,
      action: { kind: "navigate", href: "/integrations?connect=gmail" },
    },
    hand_over_job: {
      label: "Hand over one job",
      description: "Say what, and it starts",
      icon: TaskAddIcon,
      action: { kind: "chat", prompt: FIRST_JOB_PROMPT },
    },
    connect_calendar: {
      label: "Connect your calendar",
      description: "So it can prep your meetings",
      icon: CalendarIcon,
      action: {
        kind: "navigate",
        href: "/integrations?connect=googlecalendar",
      },
    },
    pick_brief_time: {
      label: "Pick when your brief comes",
      description: "Any hour that suits you",
      icon: Sun03Icon,
      action: { kind: "navigate", href: "/settings/briefings" },
    },
  };
