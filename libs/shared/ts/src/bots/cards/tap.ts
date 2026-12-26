/**
 * The one path every platform takes when a user taps a card's invoke button:
 * perform the action through the API, then let the adapter show the outcome
 * and re-render the card as the API now has it.
 *
 * @module
 */
import type { BotCardActionResult } from "../../api/generated";
import type { GaiaClient } from "../api";
import type { BotUserContext } from "../types";
import { recordBotFailure } from "../utils/failure-reasons";
import { hashLogIdentifier } from "../utils/logger";
import { wideLog, withWideEvent } from "../utils/wide-events";
import { cardAfterTap } from "./registry";
import type { Card } from "./types";

/** Shown when the API could not be reached or refused the call outright. */
const CARD_TAP_FAILED_MESSAGE =
  "Something went wrong with that button. Please try again.";

export type CardTapResult = Omit<BotCardActionResult, "card" | "text"> & {
  /** The tapped card after settlement, to replace the message; `null` leaves it as-is. */
  card: Card | null;
};

export interface CardTap {
  gaia: GaiaClient;
  user: BotUserContext;
  actionId: string;
  /** Acknowledges the tap within the platform's deadline, before the API call. */
  acknowledge?: () => Promise<void>;
  /** Shows the result: tells the tapper the outcome and updates the card message. */
  show: (result: CardTapResult) => Promise<void>;
}

/** A tapped text message as it now reads, its buttons gone; `null` leaves it as-is. */
function messageAfterTap(text: string | null | undefined): Card | null {
  return text
    ? { blocks: [{ kind: "text", markdown: text }], actions: [] }
    : null;
}

async function performCardTap(tap: CardTap): Promise<CardTapResult> {
  try {
    const result = await tap.gaia.performCardAction(
      tap.user.platform,
      tap.user.platformUserId,
      tap.actionId,
    );
    const card = result.card
      ? cardAfterTap(result.card, tap.actionId)
      : messageAfterTap(result.text);
    wideLog.setNs("card_action", {
      result: result.outcome,
      tool_name: result.card?.tool_name,
      card_updated: card !== null,
    });
    if (result.card && !card) {
      // The message keeps its old buttons; a second tap gets "already done".
      wideLog.warning("card_after_tap_unmatched", {
        tool_name: result.card.tool_name,
      });
    }
    return { outcome: result.outcome, message: result.message, card };
  } catch (error) {
    recordBotFailure("card_action_failed", error);
    return { outcome: "failed", message: CARD_TAP_FAILED_MESSAGE, card: null };
  }
}

/**
 * Handles one tap as its own unit of work. Never throws: a failure is recorded
 * on the event and, where the API call itself failed, shown to the user as
 * {@link CARD_TAP_FAILED_MESSAGE}.
 */
export async function handleCardTap(tap: CardTap): Promise<void> {
  const userHash = hashLogIdentifier(tap.user.platformUserId);
  await withWideEvent(
    "card_action",
    {
      platform: tap.user.platform,
      component: "card-tap",
      operation: "card_action",
      user_hash: userHash,
    },
    async () => {
      try {
        await tap.acknowledge?.();
      } catch (error) {
        recordBotFailure("card_tap_ack_failed", error);
        return;
      }
      // Acts for the user (approves, sends their email): leave a trail.
      wideLog.audit("card_action_requested", { user_hash: userHash });
      const result = await performCardTap(tap);
      try {
        await tap.show(result);
      } catch (error) {
        recordBotFailure("card_tap_update_failed", error);
      }
    },
  );
}
