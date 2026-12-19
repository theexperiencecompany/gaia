/**
 * Rule: however the events stream drops, ends and reconnects, once the open connection
 * has delivered everything the server sent on it, the chat shows exactly the server's
 * items with the server's text: no reply lost, none shown twice, none left stale.
 *
 * Needs tla 0.0.22, which keeps a pending promise in a model's state (0.0.21 refuses it);
 * it moves next to the other models when the pin can take 0.0.22 (release-age floor, 2026-12-21).
 *
 * Covers libs/shared/ts/src/conversation/follow.ts (createFrameFollower: the
 * connect, back off, resume-after-head loop) feeding liveStore.ts (applyFrames), the pair
 * web and desktop follow a conversation with. The real loop runs against a server whose
 * connections stay open until the model ends or drops them, and whose backoff timers fire
 * when the model says. A connection that resumes after a head gets what the server's
 * follow_screen sends (event_stream.py): a screen of only the items changed since.
 *
 * Bounds: one user message and one reply that is written, then settled; at most three
 * connections. Patches and deltas are left out (conversation/view.tla.ts covers them):
 * the server sends each change as the whole item.
 */
import { createFrameFollower } from "../../../../libs/shared/ts/src/conversation/follow";
import type { QueuedSend } from "../../../../libs/shared/ts/src/conversation/liveStore";
import { createLiveConversationStore } from "../../../../libs/shared/ts/src/conversation/liveStore";
import type { ScreenItem } from "../../../../libs/shared/ts/src/conversation/types";
import {
  fireNextTimer,
  installTimers,
  type ModelTimer,
} from "../../harness/timers";

const CONVERSATION = "c1";
const AT = "2026-11-12T10:00:00+00:00";
const MAX_CONNECTIONS = 3;
const NETWORK_DROP = new Error("network");

type Shown = { id: string; text: string; settled: boolean };

const userItem = (): ScreenItem =>
  ({
    kind: "user",
    id: "u1",
    seq: 1,
    at: AT,
    message: { kind: "user_message", id: "u1", text: "hi", surface: "web" },
  }) as unknown as ScreenItem;

const replyItem = (text: string, settled: boolean): ScreenItem =>
  ({
    kind: "reply",
    id: "r1",
    seq: 2,
    at: AT,
    bubbles: [text],
    tool_data: [],
    timeline: { steps: [], cards: [], progress: null },
    follow_up_actions: [],
    image: null,
    pinned: false,
    quote: null,
    outcome: settled ? "answered" : null,
    failure: null,
    failure_line: null,
    narrates: [],
    retry_target: null,
    files: [],
  }) as unknown as ScreenItem;

/** The server's log, written in this order: the user's message, the reply's first text, the settled reply. */
const WRITES = [
  { id: "u1", text: "hi", settled: false, kind: "screen_insert" },
  { id: "r1", text: "a", settled: false, kind: "screen_insert" },
  { id: "r1", text: "ab", settled: true, kind: "screen_update" },
] as const;

interface Connection {
  after: number;
  lines: string[];
  onData: (raw: string) => void;
  signal: AbortSignal;
  resolve: () => void;
  reject: (error: Error) => void;
  isOver: boolean;
}

let written = 0;
let connections = 0;
const timers: ModelTimer[] = [];
const opened: Connection[] = [];

installTimers(timers);

const itemOf = (shown: Shown) =>
  shown.id === "u1" ? userItem() : replyItem(shown.text, shown.settled);

/** Each item as the server holds it now, with the head of its last change. */
const serverItems = () => {
  const items = new Map<string, { shown: Shown; head: number }>();
  WRITES.slice(0, written).forEach(({ id, text, settled }, index) => {
    items.set(id, { shown: { id, text, settled }, head: index + 1 });
  });
  return [...items.values()];
};

const line = (frame: object) => JSON.stringify({ frame });

const current = () => opened.find((connection) => !connection.isOver);

const live = createLiveConversationStore<QueuedSend>();

/** The server sends only frames the wire schema accepts, so the model reads them as JSON; the schema is not what this checks. */
const readFrame = (raw: string) => ({
  ok: true as const,
  frame: JSON.parse(raw).frame,
});

const follower = createFrameFollower(
  {
    subscribe: (_id, onData, signal, after) =>
      new Promise<void>((resolve, reject) => {
        connections += 1;
        const changed = serverItems().filter(({ head }) => head > (after ?? 0));
        opened.push({
          after: after ?? 0,
          lines: [
            line({
              kind: "screen",
              items: changed.map(({ shown }) => itemOf(shown)),
              head: written,
            }),
          ],
          onData,
          signal,
          resolve,
          reject,
          isOver: false,
        });
      }),
    isNotFound: () => false,
    statusOf: () => undefined,
    apply: (id, frame) =>
      live.useLiveConversationStore.getState().applyFrames(id, [frame]),
    retitle: () => undefined,
    prepare: () => Promise.resolve(),
    onInvalidFrame: () => undefined,
    onReopen: () => undefined,
    onDrop: () => undefined,
  },
  readFrame,
);

follower.open(CONVERSATION);

export const serverWrites = () => {
  if (written >= WRITES.length) return;
  const write = WRITES[written];
  written += 1;
  const connection = current();
  connection?.lines.push(
    line({ kind: write.kind, item: itemOf(write), head: written }),
  );
};

export const deliver = () => {
  const connection = current();
  if (!connection || connection.lines.length === 0 || connection.signal.aborted)
    return;
  const [raw] = connection.lines.splice(0, 1);
  connection.onData(raw);
};

/** The server closes the stream once it has sent everything. */
export const serverEnds = () => {
  const connection = current();
  if (
    !connection ||
    connection.lines.length > 0 ||
    connections >= MAX_CONNECTIONS
  )
    return;
  connection.isOver = true;
  connection.resolve();
};

/** The network drops the stream; whatever it had not delivered is lost. */
export const connectionDrops = () => {
  const connection = current();
  if (!connection || connections >= MAX_CONNECTIONS) return;
  connection.isOver = true;
  connection.lines = [];
  connection.reject(NETWORK_DROP);
};

export const backoffEnds = () => {
  fireNextTimer(timers);
};

const shownItems = (): Shown[] =>
  (
    live.liveConversation(CONVERSATION).view.items as unknown as {
      id: string;
      bubbles?: string[];
      outcome?: string | null;
    }[]
  ).map((item) => ({
    id: item.id,
    text: item.id === "u1" ? "hi" : (item.bubbles?.[0] ?? ""),
    settled: item.id === "u1" ? false : item.outcome !== null,
  }));

export const caughtUpShowsServerScreen = () => {
  const connection = current();
  if (!connection || connection.lines.length > 0) return true;
  const expected = serverItems().map(({ shown }) => shown);
  const shown = shownItems();
  return (
    shown.length === expected.length &&
    expected.every(
      (item, index) =>
        shown[index].id === item.id &&
        shown[index].text === item.text &&
        shown[index].settled === item.settled,
    )
  );
};
