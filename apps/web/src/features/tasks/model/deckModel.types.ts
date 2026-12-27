import type { LinkAnswerRequest } from "@shared/api/generated";

import type { Changeable } from "@/features/tasks/stores/askEditsStore";

/** Right does it, left leaves it for later. */
export type Way = "yes" | "later";

/** What throwing a card one way comes to. */
export interface Throw {
  label: string;
  /** Its label says what is missing, and until then the card stays. */
  isReady: boolean;
  /** What GAIA is told; unset when nothing is, and the card only steps aside. */
  request?: LinkAnswerRequest;
  /** Said with an Undo beside it, for what can be taken back. */
  undoable?: string;
  /** Put right in GAIA itself, on this page of it. */
  opens?: string;
  /** It asks when first, and until then the card stays. */
  asksWhen?: boolean;
}

/** The line to GAIA under a card. */
export interface Saying {
  label: string;
  /** The texts it changes on the card, to read before a yes; without them its words are the answer. */
  texts?: Changeable[];
}
