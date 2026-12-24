import type {
  OnboardingAnswers,
  OnboardingPhaseUpdateRequest,
  OnboardingRequest,
  OnboardingResponse,
} from "@gaia/shared/api/generated";
import { api } from "@/lib/api";

const SAVE_TIMEOUT_MS = 15_000;
/** Finishing also writes the first chat. */
const FINISH_TIMEOUT_MS = 30_000;

export const onboardingApi = {
  save: (answers: OnboardingAnswers) =>
    api.put("/onboarding/answers", answers, { timeoutMs: SAVE_TIMEOUT_MS }),
  report: (phase: OnboardingPhaseUpdateRequest["phase"]) =>
    api.post("/onboarding/phase", { phase }),
  complete: (request: OnboardingRequest) =>
    api.post<OnboardingResponse>("/onboarding", request, {
      timeoutMs: FINISH_TIMEOUT_MS,
    }),
};
