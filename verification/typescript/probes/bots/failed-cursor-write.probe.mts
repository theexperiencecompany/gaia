// Probe (bots_shared.failed_cursor_write_retried): the last delivery report GAIA's API refuses is
// never sent again (the follower marks it recorded), so the server keeps the older cursor. Does a
// restarted bot then send the reply a second time? It does not: the earlier partial-reply report holds.
// Real ConversationFollower and recordDeliveryReport; only the platform and GAIA's API are stubbed.
// Run from verification/typescript on the M4:
//   node --import tsx --import ./loader/register.mjs ./probes/bots/failed-cursor-write.probe.mts
import { recordDeliveryReport } from "../../../../libs/shared/ts/src/bots/adapter/delivery-report.ts";
import { ConversationFollower } from "../../../../libs/shared/ts/src/bots/conversation/follower.ts";

const AT = "2026-11-12T10:00:00+00:00";
const user = { kind: "user", id: "u1", seq: 1, at: AT, message: { kind: "user_message", id: "u1", text: "hi", surface: "discord" } };
const reply = {
  kind: "reply", id: "r1", seq: 2, at: AT, bubbles: ["hello"], tool_data: [],
  timeline: { steps: [], cards: [], progress: null }, follow_up_actions: [], image: null, pinned: false,
  quote: null, outcome: "answered", failure: null, failure_line: null, narrates: [], retry_target: null, files: [],
};
const frames = [
  { kind: "screen", items: [user, reply], head: 2 },
  { kind: "state", head: 2, display: "idle", work: [] },
];

/** The cursor GAIA's API holds; the first report that moves it to the reply's seq is refused (a 400, which no retry fixes). */
let server = { delivered_seq: 0, partial_reply: null as unknown, owed_reactions: [] as unknown[] };
let writes = 0;
const gaia = {
  recordDelivered: async (_conversationId: string, report: { delivered_seq: number; partial_reply: unknown }) => {
    writes += 1;
    if (report.delivered_seq === 2 && writes <= 2) throw Object.assign(new Error("bad request"), { status: 400 });
    server = { ...server, delivered_seq: report.delivered_seq, partial_reply: report.partial_reply };
  },
};

const platformSends: string[] = [];
const surface = {
  send: async (text: string) => { platformSends.push(text); return { id: `m${platformSends.length}`, edit: async () => undefined }; },
  reopen: () => ({ id: "m0", edit: async () => undefined, delete: async () => undefined }),
  react: async () => "placed", startTyping: () => () => undefined, sendFile: async () => undefined,
  sendNotice: async () => undefined, sendPhoto: async () => undefined, windowClosed: async () => false,
  requester: { sendNotice: async () => undefined, sendPhoto: async () => undefined },
  links: { pricing: "https://heygaia.io/pricing" },
};

const follow = async (from: typeof server) => {
  const follower = new ConversationFollower(
    {
      floor: from.delivered_seq, partialReply: from.partial_reply as never, owedReactions: [], placedReactions: [],
      record: (report) => recordDeliveryReport(gaia as never, "discord", "c1", report),
    },
    { editIntervalMs: 0, streaming: false, platform: "discord" },
    surface as never,
    "c1",
  );
  follower.expect(1);
  for (const frame of frames) await follower.apply(frame as never);
  // A later change that leaves the cursor where it is: the report is skipped as already recorded.
  await follower.apply({ kind: "state", head: 2, display: "idle", work: [] } as never);
  follower.close();
  return follower;
};

const first = await follow(server);
console.log(`first follow: platform got ${JSON.stringify(platformSends)}; the follower believes it recorded delivered_seq=${first.delivered.delivered_seq}; API writes attempted: ${writes}`);
console.log(`GAIA's API holds delivered_seq=${server.delivered_seq}, partial_reply=${JSON.stringify(server.partial_reply)}`);
await follow(server);
console.log(`bot restarted, new follow from the API's cursor: platform got ${JSON.stringify(platformSends)}`);
console.log(platformSends.length === 2 ? "DUPLICATE: the reply was sent twice after the restart" : "no duplicate: the earlier partial-reply report already told the restarted follow the reply is out");
process.exit(0);
