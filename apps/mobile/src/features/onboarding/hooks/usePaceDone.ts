import {
  selectPaceDone,
  usePaceStore,
} from "@gaia/shared/onboarding/state/paceStore";

/** Whether GAIA has finished saying the turn with this key. */
export const usePaceDone = (revealKey: string) =>
  usePaceStore(selectPaceDone(revealKey));
