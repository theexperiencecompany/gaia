/**
 * Real time passing in the runner, for a page effect the runner cannot observe:
 * a CSS transition running out, or a scroll settling before the next step.
 * Wait on the effect itself when there is one to wait on.
 */
export function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
