import type {
  Mascot,
  OnboardingAnswers,
  OnboardingRequest,
  OnboardingResponse,
} from "@gaia/shared/api/generated";
import type { ReportedOnboardingStep } from "@gaia/shared/onboarding/hooks/useStepReports";
import type { OnboardingProgress } from "@gaia/shared/onboarding/state/persist";
import type { OnboardingState } from "@gaia/shared/onboarding/state/types";
import type { PlanStore } from "@/features/billing/offers";
import type { UserProfile } from "@/lib/session";
import type { PassedSteps } from "./steps";

export interface PlanStatus {
  /** Unknown is not "none": only a definite answer shows the plan step. */
  state: "loading" | "failed" | "none" | "active";
  check: () => Promise<unknown>;
}

/** Connecting Gmail. */
export interface InboxPort {
  isConnected: boolean;
  /** Runs Google's own sign-in. Closing it is not a failure. */
  connect: () => Promise<"connected" | "dismissed" | "failed">;
}

/** Asking to send notifications. */
export interface ReachPort {
  /** Whether the system would still show its prompt. */
  canAsk: () => Promise<boolean>;
  /** Settles once they have answered the system. */
  accept: () => Promise<void>;
  decline: () => Promise<void>;
}

/** Everything onboarding needs from outside, so /dev/onboarding can run it with no server. */
export interface OnboardingPorts {
  user: UserProfile;
  /** Absent when the account has no real name; one made up from the email is never used. */
  firstName: string | undefined;
  /** Their own GAIA, when they already have one. */
  mascot: Mascot | undefined;
  /** Keeps their GAIA. It is worn here at once, whatever the server answers. */
  saveMascot: (mascot: Mascot) => Promise<unknown>;
  serverDraft: Partial<OnboardingState> | null;
  progress: OnboardingProgress;
  passedSteps: PassedSteps;
  save: (answers: OnboardingAnswers) => Promise<unknown>;
  onSaved: () => void;
  report: (step: ReportedOnboardingStep) => Promise<unknown>;
  inbox: InboxPort;
  plan: PlanStatus;
  /** What can be bought here; undefined where plans are not sold. */
  planStore: PlanStore | undefined;
  reach: ReachPort;
  complete: (request: OnboardingRequest) => Promise<OnboardingResponse>;
  onFinished: () => void;
  onSignOut: () => void;
  onContactSupport: () => void;
}
