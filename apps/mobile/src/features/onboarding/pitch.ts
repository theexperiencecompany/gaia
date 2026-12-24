import type { OnboardingNeed } from "@gaia/shared/onboarding/questions";
import { WORDS } from "./words";

const { headlines, anyHeadline, andMore, anything, examples } = WORDS.paywall;

export interface Pitch {
  headline: string;
  line: string;
  /** What GAIA Pro is, in words the headline has not used. */
  includes: string;
}

/** How GAIA asks to be hired: by the first job they handed it, and then everything else. */
export function pitchFor([first]: readonly OnboardingNeed[]): Pitch {
  return first
    ? { headline: headlines[first], line: andMore, includes: anything }
    : { headline: anyHeadline, line: anything, includes: examples };
}
