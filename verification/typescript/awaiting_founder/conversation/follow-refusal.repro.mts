// Repro (shared_conversation.reopen_after_stop_resumes): after the events stream is refused
// (401/403), the follower keeps the dead connection, so opening the same conversation again
// joins it and never dials. Real createConversationFollower; only the transport is stubbed.
// Run from verification/typescript on the M4:  node --import tsx ./awaiting_founder/conversation/follow-refusal.repro.mts
import { createConversationFollower } from "../../../../libs/shared/ts/src/conversation/follow.ts";

let dials = 0;
const refused = Object.assign(new Error("forbidden"), { status: 403 });
const follower = createConversationFollower({
  subscribe: async () => {
    dials += 1;
    if (dials === 1) throw refused;
    await new Promise<never>(() => undefined);
  },
  isNotFound: () => false,
  statusOf: (error) => (error as { status?: number }).status,
  apply: () => null,
  retitle: () => undefined,
  prepare: async () => undefined,
  onInvalidFrame: () => undefined,
  onReopen: () => undefined,
  onDrop: () => undefined,
});
const settle = () => new Promise((resolve) => setTimeout(resolve, 20));

const releaseFirst = follower.open("c1");
await settle();
console.log(`first open: dialled ${dials} time(s); the stream was refused with 403`);
const releaseSecond = follower.open("c1");
await settle();
console.log(`second open of the same conversation while the first holder stays: dialled ${dials} time(s)`);
console.log(dials === 1 ? "REPRODUCED: the second open joined the dead connection and never dialled" : "not reproduced");
releaseFirst();
releaseSecond();
const releaseAgain = follower.open("c1");
await settle();
console.log(`after every holder released and the conversation opened again: dialled ${dials} time(s)`);
releaseAgain();
process.exit(0);
