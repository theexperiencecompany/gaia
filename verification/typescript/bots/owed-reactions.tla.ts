/**
 * Rule: a reaction a bot follow takes on is never lost and never reported twice.
 * Every (message, emoji) owed is, at every moment, in exactly one place: still
 * owed (handed to the next follow through the cursor), settled and waiting for
 * the next delivery report, or taken by a report.
 *
 * Covers libs/shared/ts/src/bots/conversation/owed-reactions.ts (OwedReactions),
 * driven the way follower.ts drives it: the cursor's owed reactions seed it
 * (constructor), renderReaction owes then settles (follower.ts:470-481), and
 * recordDelivered reads unreported then takes it (follower.ts:857-874). A lost
 * reaction never reaches the platform; a twice-reported one is counted twice.
 *
 * Bounds: two messages, two emoji, one reaction carried in from the cursor, three renders.
 */
import { OwedReactions } from "../../../libs/shared/ts/src/bots/conversation/owed-reactions";

type Message = "m1" | "m2";
type Emoji = "thumbs_up" | "heart";

const owedReactions = new OwedReactions([
  { message_id: "m1", emoji: "thumbs_up" },
]);

/** Ghost state: what the follow took on, and what reports carried, as "message emoji" keys. */
let takenOn: string[] = ["m1 thumbs_up"];
let reported: string[] = [];
let renders = 0;

const key = (messageId: string, emoji: string) => `${messageId} ${emoji}`;

/** A render owes a new reaction, or again one still owed: the cursor seeded it and its item renders now. */
export const owe = (messageId: Message, emoji: Emoji) => {
  const k = key(messageId, emoji);
  const stillOwed = owedReactions.all.some(
    (r) => r.message_id === messageId && r.emoji === emoji,
  );
  if (renders >= 3 || (takenOn.includes(k) && !stillOwed)) return;
  renders += 1;
  owedReactions.owe({ message_id: messageId, emoji });
  if (!takenOn.includes(k)) takenOn = [...takenOn, k];
};

export const settle = (messageId: Message) => {
  if (!owedReactions.has(messageId)) return;
  owedReactions.settle(messageId);
};

export const report = () => {
  const placed = [...owedReactions.unreported];
  if (placed.length === 0) return;
  owedReactions.takeUnreported();
  reported = [...reported, ...placed.map((r) => key(r.message_id, r.emoji))];
};

const count = (list: readonly string[], k: string) =>
  list.filter((entry) => entry === k).length;

export const everyReactionInExactlyOnePlace = () => {
  const owed = owedReactions.all.map((r) => key(r.message_id, r.emoji));
  const unreported = owedReactions.unreported.map((r) =>
    key(r.message_id, r.emoji),
  );
  return takenOn.every(
    (k) => count(owed, k) + count(unreported, k) + count(reported, k) === 1,
  );
};
