/** Types for one-tap onboarding link codes — see `link-codes.ts`. */

import type { GaiaClient } from "./api";
import type { MessageTarget } from "./types";

export interface ParsedLinkCode {
  code: string;
  /** The message with the code (and its separator) removed. */
  text: string;
}

/** `unknown` when the check itself failed — which is not "not linked". */
export type LinkState = "linked" | "unlinked" | "unknown";

/** Why a redemption was refused, as far as the person tapping is concerned.
 *
 * ``failed`` is the one that is not about them: GAIA broke. It still gets an
 * answer, because this is the user's first-ever message. */
export type LinkCodeFailure =
  | "expired"
  | "conflict"
  | "account-has-other"
  | "plan"
  | "failed";

/** The person a one-tap code or an answer came from, and the chat to reply in. */
export interface LinkCodeSender {
  gaia: GaiaClient;
  target: MessageTarget;
  /** Whether this sender is linked to a GAIA account, asked of the API. */
  linkState: () => Promise<LinkState>;
  /** Whether this process already saw them linked; costs no request. */
  knownLinked: () => boolean;
}
