import {
  isHeardFrom,
  professionOptions,
} from "@/features/onboarding/constants";
import type { ProfessionValue } from "@/features/onboarding/constants/options.types";
import type { DemoPresets } from "../hooks/useDemoFlow";

/** Query params an outreach link may carry; anything unknown is ignored. */
export interface DemoSearchParams {
  role?: string;
  from?: string;
}

export const isProfession = (value: string): value is ProfessionValue =>
  professionOptions.some((option) => option.value === value);

export function presetsFrom(params: DemoSearchParams): DemoPresets {
  const { role, from } = params;
  return {
    role: role && isProfession(role) ? role : null,
    heardFrom: from && isHeardFrom(from) ? from : null,
  };
}
