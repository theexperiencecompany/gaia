import type { LinkAnswerRequest } from "@shared/api/generated";

import type {
  Changeable,
  KeptEdits,
} from "@/features/tasks/stores/askEditsStore";

/** Right does it, left leaves it for later. */
export type Way = "yes" | "later";

/** What throwing a card one way comes to. */
export interface Throw {
  label: string;
  /** What GAIA is told; unset when nothing is, and the card only steps aside. */
  body?: LinkAnswerRequest;
  /** Said with an Undo beside it, for what can be taken back. */
  undoable?: string;
  /** Put right in GAIA itself, on this page of it. */
  opens?: string;
}

/** What the user did to a card before they threw it. */
export interface CardEdits extends Pick<KeptEdits, "words" | "picked" | "own"> {
  /** The approvals still ticked. */
  ticked: string[];
}

/** The line to GAIA under a card. */
export interface Saying {
  label: string;
  /** The texts it changes on the card, to read before a yes; without them its words are the answer. */
  texts?: Changeable[];
}
