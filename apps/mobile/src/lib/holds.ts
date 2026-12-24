import { createHolds } from "@gaia/shared/app-updates";
import { useEffect } from "react";

/** What the app must not be reloaded under: an open sheet, a picker, a filled-in field, a change being sent. */
export const { hold, isHeld } = createHolds();

/** Keep the app from reloading while something on screen needs it to stay. */
export function useHold(isHolding: boolean): void {
  useEffect(() => (isHolding ? hold() : undefined), [isHolding]);
}

export async function holdWhile<T>(work: Promise<T>): Promise<T> {
  const letGo = hold();
  try {
    return await work;
  } finally {
    letGo();
  }
}
