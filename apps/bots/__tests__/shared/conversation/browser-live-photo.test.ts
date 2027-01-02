/**
 * A browser run's one live photo, driven through the real follower. Every step used to
 * be its own photo message, so a long run buzzed the user's chat once per page.
 */
import { ConversationFollower, type StreamingOptions } from "@gaia/shared/bots";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  groupedTimeline,
  insertFrame,
  screenFrame,
  stateFrame,
  updateFrame,
  workItem,
} from "../../../../../libs/shared/ts/src/conversation/testing";
import {
  type Call,
  EDITING,
  feed,
  inbound,
  type PlatformBehaviour,
  recorder,
  startAfter,
} from "./follower-platform";

const REPLAY = "https://gaia.test/replay/r1";
const shot = (n: number) => `https://cdn.test/step-${n}.png`;

type BrowserCard = { tool_name: string; data: Record<string, unknown> };
const card = (data: Record<string, unknown>): BrowserCard => ({
  tool_name: "browser_task_data",
  data,
});
const step = (n: number, over: Record<string, unknown> = {}) =>
  card({
    kind: "step",
    index: n,
    goal: `Step ${n}`,
    url: `https://example.test/${n}`,
    screenshot: shot(n),
    frame_digest: `f${n}`,
    ...over,
  });
const steps = (from: number, to: number) =>
  Array.from({ length: to - from + 1 }, (_, at) => step(from + at));
const handoff = (status: "pending" | "completed") =>
  card({
    kind: "handoff",
    handoff_id: "h1",
    category: "credentials",
    reason: "Sign in",
    status,
    mode: "take_over",
  });
const session = (id: string) =>
  card({ kind: "session", session_id: id, status: "running", task: "Look" });
const result = card({
  kind: "result",
  status: "completed",
  success: true,
  summary: "Done.",
  replay_url: REPLAY,
});

const work = (
  cards: BrowserCard[],
  status: "running" | "done" | "cancelled" = "running",
) =>
  updateFrame({
    ...workItem("t1", 2, status),
    timeline: groupedTimeline(cards),
  });

/** A follow of one browser run, and what the requester's chat was sent. */
async function followRun(
  behaviour: PlatformBehaviour = {},
  options: StreamingOptions = EDITING,
) {
  const { surface, calls } = recorder(behaviour);
  const follower = new ConversationFollower(
    startAfter(0),
    options,
    surface,
    "c1",
  );
  await feed(follower, [
    screenFrame([inbound("u1", 1, "11")]),
    insertFrame(workItem("t1", 2, "running")),
  ]);
  return {
    follower,
    calls,
    /** Each card list as its own frame, the way steps arrive one after another. */
    show: async (...lists: BrowserCard[][]) => {
      for (const cards of lists) await follower.apply(work(cards));
    },
    chat: () => calls.filter((call) => call.op !== "typing"),
  };
}

const photo = (id: string, n: number, caption = `Step ${n}`): Call => ({
  op: "live-photo",
  id,
  url: shot(n),
  caption,
});
const edit = (id: string, n: number, caption = `Step ${n}`): Call => ({
  op: "live-photo-edit",
  id,
  url: shot(n),
  caption,
});
const recap: Call = { op: "notice", bubbles: [REPLAY] };

const telegramError = (
  status: number,
  description: string,
  retryAfter?: number,
) =>
  Object.assign(new Error(`Call failed! (${status}: ${description})`), {
    error_code: status,
    description,
    ...(retryAfter !== undefined && {
      parameters: { retry_after: retryAfter },
    }),
  });

describe("a browser run's live photo", () => {
  it("posts one message for a twenty-step run and swaps each later step into it", async () => {
    const run = await followRun();

    await run.show(...Array.from({ length: 20 }, (_, n) => steps(1, n + 1)));
    await run.show([...steps(1, 20), result]);

    expect(run.chat()).toEqual([
      photo("p1", 1),
      ...Array.from({ length: 19 }, (_, n) => edit("p1", n + 2)),
      recap,
    ]);
  });

  it("shows only the newest of the steps that arrive together", async () => {
    const run = await followRun();

    await run.show(steps(1, 5), steps(1, 9));

    expect(run.chat()).toEqual([photo("p1", 5), edit("p1", 9)]);
  });

  it("changes nothing for a step whose page looks the same", async () => {
    const run = await followRun();
    const still = step(2, {
      url: "https://example.test/1",
      frame_digest: "f1",
    });

    await run.show([step(1)], [step(1), still]);

    expect(run.chat()).toEqual([photo("p1", 1)]);
  });

  it("keeps the picture and changes the caption for a step with no screenshot", async () => {
    const run = await followRun();
    const blind = step(2, { screenshot: null, frame_digest: null });
    const blank = step(3, {
      url: "about:blank",
      screenshot: null,
      frame_digest: null,
    });

    await run.show([step(1)], [step(1), blind], [step(1), blind, blank]);

    expect(run.chat()).toEqual([
      photo("p1", 1),
      edit("p1", 1, "Step 2"),
      edit("p1", 1, "Step 3"),
    ]);
  });

  it("gives each browser of a run a photo of its own", async () => {
    const run = await followRun();
    const tally = [session("s1"), step(1, { session_id: "s1" })];
    const luma = [
      session("s2"),
      step(2, { session_id: "s2", screenshot: null }),
    ];
    const both = [...tally, ...luma, step(3, { session_id: "s2" })];

    await run.show(tally);
    await run.show([...tally, ...luma]);
    await run.show(both);
    await run.show([...both, step(4, { session_id: "s1" })]);

    expect(run.chat()).toEqual([photo("p1", 1), photo("p2", 3), edit("p1", 4)]);
  });

  it("keeps the page when the same browser says it waits on the user", async () => {
    const run = await followRun();
    const waits = [session("s1"), step(1), session("s1")];

    await run.show(waits);
    await run.show([...waits, step(2, { screenshot: null })]);

    expect(run.chat()).toEqual([photo("p1", 1), edit("p1", 1, "Step 2")]);
  });

  it("sends nothing for steps that come before the first screenshot", async () => {
    const run = await followRun();
    const blank = step(1, { url: "about:blank" });
    const blind = step(2, { screenshot: null, frame_digest: null });

    await run.show([blank], [blank, blind]);
    expect(run.chat()).toEqual([]);

    await run.show([blank, blind, step(3)]);
    expect(run.chat()).toEqual([photo("p1", 3)]);
  });

  it("posts a new photo below a hand-off's ask, and edits that one from then on", async () => {
    const run = await followRun();
    const asked = [step(1), step(2), handoff("pending")];

    await run.show([step(1)], asked);
    await run.show([...asked, handoff("completed"), step(3)]);
    await run.show([...asked, handoff("completed"), step(3), step(4)]);

    expect(run.chat()).toEqual([
      photo("p1", 1),
      edit("p1", 2),
      photo("p2", 3),
      edit("p2", 4),
    ]);
  });

  it("shows the page again after a hand-off even when it looks the same", async () => {
    const run = await followRun();

    await run.show([step(1), handoff("pending")]);
    await run.show([step(1), handoff("pending"), step(1)]);

    expect(run.chat()).toEqual([photo("p1", 1), photo("p2", 1)]);
  });

  it("starts one new photo per hand-off, not another when it is resolved", async () => {
    const run = await followRun();
    const upToStep2 = [step(1), handoff("pending"), step(2)];

    await run.show([step(1)], [step(1), handoff("pending")], upToStep2);
    await run.show([...upToStep2, handoff("completed"), step(3)]);

    expect(run.chat()).toEqual([photo("p1", 1), photo("p2", 2), edit("p2", 3)]);
  });

  it("never posts the page from before a hand-off again below it", async () => {
    const run = await followRun({
      refusePhotoEdit: () => telegramError(502, "Bad Gateway"),
    });
    const asked = [step(1), step(2), handoff("pending")];
    const blind = step(3, { screenshot: null, frame_digest: null });

    await run.show([step(1)], asked, [...asked, blind]);
    await run.follower.apply(work([...asked, blind], "done"));

    expect(run.chat()).toEqual([photo("p1", 1)]);
  });

  it("gives each run its own photo", async () => {
    const run = await followRun();

    await run.show([step(1)]);
    await run.follower.apply(
      insertFrame({
        ...workItem("t2", 3, "running"),
        timeline: groupedTimeline([step(7)]),
      }),
    );
    await run.show([step(1), step(2)]);

    expect(run.chat()).toEqual([photo("p1", 1), photo("p2", 7), edit("p1", 2)]);
  });

  it("shows no step at all where messages cannot be edited, only the recap", async () => {
    const run = await followRun({ noLivePhotos: true });

    await run.show(steps(1, 3), steps(1, 6), [...steps(1, 6), result]);

    expect(run.chat()).toEqual([recap]);
  });
});

describe("the page a live photo names", () => {
  /** The page each photo or edit was sent with, in order. */
  async function pagesOf(...cards: BrowserCard[]) {
    const { surface } = recorder();
    const pages: (string | undefined)[] = [];
    surface.requester.postLivePhoto = async (_url, _caption, first) => {
      pages.push(first);
      return {
        replace: async (_next, _text, page) => {
          pages.push(page);
        },
      };
    };
    const follower = new ConversationFollower(
      startAfter(0),
      EDITING,
      surface,
      "c1",
    );
    await feed(follower, [
      screenFrame([inbound("u1", 1, "11")]),
      insertFrame(workItem("t1", 2, "running")),
    ]);
    for (const at of cards.keys())
      await follower.apply(work(cards.slice(0, at + 1)));
    return pages;
  }

  it("is its title and site, or the site alone when it has no title", async () => {
    expect(
      await pagesOf(step(1, { title: " Flights to Goa " }), step(2)),
    ).toEqual(["Flights to Goa · example.test", "example.test"]);
  });

  it("stays with the picture when a later step has only a caption", async () => {
    expect(
      await pagesOf(
        step(1, { title: "Flights" }),
        step(2, { title: "Hotels", screenshot: null, frame_digest: null }),
      ),
    ).toEqual(["Flights · example.test", "Flights · example.test"]);
  });
});

describe("a live photo the platform refuses", () => {
  it.each([
    ["the user deleted it", telegramError(400, "message to edit not found")],
    ["the edit is rejected", telegramError(400, "Bad Request: wrong file")],
    ["the platform is down", telegramError(502, "Bad Gateway")],
  ])("never becomes a new message when %s", async (_why, refusal) => {
    const run = await followRun({ refusePhotoEdit: () => refusal });

    await run.show(...Array.from({ length: 6 }, (_, n) => steps(1, n + 1)));
    await run.show([...steps(1, 6), result]);

    expect(run.follower.deliveryFailed).toBe(false);
    expect(run.chat()).toEqual([photo("p1", 1), recap]);
  });

  it("catches up on the next step after one edit fails", async () => {
    const refusals = [telegramError(400, "Bad Request: wrong file")];
    const run = await followRun({
      refusePhotoEdit: () => refusals.shift() ?? null,
    });

    await run.show([step(1)], steps(1, 2), steps(1, 3));

    expect(run.chat()).toEqual([photo("p1", 1), edit("p1", 3)]);
  });

  it("shows a refused frame again when the next step's page looks the same", async () => {
    const refusals = [telegramError(400, "Bad Request: wrong file")];
    const run = await followRun({
      refusePhotoEdit: () => refusals.shift() ?? null,
    });

    await run.show([step(1)], steps(1, 2), [...steps(1, 2), step(2)]);

    expect(run.chat()).toEqual([photo("p1", 1), edit("p1", 2)]);
  });

  it("asks once for a frame the platform rejects, however often the work changes", async () => {
    let asked = 0;
    const run = await followRun({
      refusePhotoEdit: () => {
        asked += 1;
        return telegramError(400, "Bad Request: wrong file");
      },
    });

    await run.show([step(1)], steps(1, 2));
    for (let change = 0; change < 5; change += 1)
      await run.follower.apply(
        updateFrame({
          ...workItem("t1", 2, "running"),
          pinned: change % 2 === 0,
          timeline: groupedTimeline(steps(1, 2)),
        }),
      );

    expect(asked).toBe(1);
  });

  it("lands the last step a brief outage refused when the run ends", async () => {
    const refusals = [telegramError(502, "Bad Gateway")];
    const run = await followRun({
      refusePhotoEdit: () => refusals.shift() ?? null,
    });

    await run.show([step(1)], steps(1, 2));
    expect(run.chat()).toEqual([photo("p1", 1)]);
    await run.follower.apply(work([...steps(1, 2)], "done"));

    expect(run.chat()).toEqual([photo("p1", 1), edit("p1", 2)]);
  });

  it("posts on a later step when the first post was refused", async () => {
    let refuse = true;
    const { surface, calls } = recorder();
    const post = surface.requester.postLivePhoto;
    surface.requester.postLivePhoto = async (url, caption) => {
      if (refuse) throw telegramError(400, "Bad Request: wrong file");
      if (!post) throw new Error("the recorder takes live photos");
      return post(url, caption);
    };
    const follower = new ConversationFollower(
      startAfter(0),
      EDITING,
      surface,
      "c1",
    );
    await feed(follower, [
      screenFrame([inbound("u1", 1, "11")]),
      insertFrame(workItem("t1", 2, "running")),
      work([step(1)]),
    ]);
    refuse = false;
    await feed(follower, [work(steps(1, 2)), work(steps(1, 3))]);

    expect(calls).toEqual([photo("p1", 2), edit("p1", 3)]);
  });

  it("ends the follow when an edit finds the bot blocked", async () => {
    const run = await followRun({
      refusePhotoEdit: () =>
        telegramError(403, "Forbidden: bot was blocked by the user"),
    });

    await run.show([step(1)]);

    await expect(run.show(steps(1, 2))).rejects.toThrow("blocked");
    expect(run.follower.deliveryFailed).toBe(true);
  });
});

describe("a live photo's edit rate", () => {
  const PACED: StreamingOptions = { ...EDITING, editIntervalMs: 1000 };

  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("edits once per interval, with the newest step", async () => {
    const run = await followRun({}, PACED);

    await run.show(steps(1, 1), steps(1, 2), steps(1, 3), steps(1, 4));
    expect(run.chat()).toEqual([photo("p1", 1)]);

    await vi.advanceTimersByTimeAsync(999);
    expect(run.chat()).toEqual([photo("p1", 1)]);
    await vi.advanceTimersByTimeAsync(1);
    expect(run.chat()).toEqual([photo("p1", 1), edit("p1", 4)]);

    await vi.advanceTimersByTimeAsync(10_000);
    expect(run.chat()).toHaveLength(2);
  });

  it("waits on one timer however many steps arrive, and on none when all are shown", async () => {
    const run = await followRun({}, PACED);

    await run.show([step(1)], [step(1), step(1)]);
    expect(vi.getTimerCount()).toBe(0);
    await run.show(steps(1, 2), steps(1, 3), steps(1, 4));

    expect(vi.getTimerCount()).toBe(1);
  });

  it("edits at once when the interval has passed", async () => {
    const run = await followRun({}, PACED);

    await run.show([step(1)]);
    await vi.advanceTimersByTimeAsync(1000);
    await run.show(steps(1, 2));

    expect(run.chat()).toEqual([photo("p1", 1), edit("p1", 2)]);
  });

  it("puts the last step up before the recap instead of waiting", async () => {
    const run = await followRun({}, PACED);

    await run.show([step(1)], steps(1, 2), [...steps(1, 2), result]);

    expect(run.chat()).toEqual([photo("p1", 1), edit("p1", 2), recap]);
  });

  it.each(["done", "cancelled"] as const)(
    "puts the last step up when the work is %s with its browser still open",
    async (status) => {
      const run = await followRun({}, PACED);

      await run.show([step(1)], steps(1, 2));
      await run.follower.apply(work(steps(1, 2), status));

      expect(run.chat()).toEqual([photo("p1", 1), edit("p1", 2)]);
    },
  );

  it("waits as long as a rate limit asks before the next edit", async () => {
    const refusals = [telegramError(429, "Too Many Requests", 7)];
    const run = await followRun(
      { refusePhotoEdit: () => refusals.shift() ?? null },
      PACED,
    );

    await run.show([step(1)]);
    await vi.advanceTimersByTimeAsync(1000);
    await run.show(steps(1, 2));
    await run.show(steps(1, 3));
    await vi.advanceTimersByTimeAsync(6999);
    expect(run.chat()).toEqual([photo("p1", 1)]);
    await vi.advanceTimersByTimeAsync(1);

    expect(run.chat()).toEqual([photo("p1", 1), edit("p1", 3)]);
  });

  it("keeps to a rate limit when the run ends before it is over", async () => {
    const refusals = [telegramError(429, "Too Many Requests", 7)];
    const refused = vi.fn(() => refusals.shift() ?? null);
    const run = await followRun({ refusePhotoEdit: refused }, PACED);

    await run.show([step(1)]);
    await vi.advanceTimersByTimeAsync(1000);
    await run.show(steps(1, 2));
    await run.show([...steps(1, 2), result]);

    // Asking again sooner makes the platform refuse for longer; the recap does not wait for it.
    expect(refused).toHaveBeenCalledTimes(1);
    expect(run.chat()).toEqual([photo("p1", 1), recap]);
    await vi.advanceTimersByTimeAsync(7000);
    expect(run.chat()).toEqual([photo("p1", 1), recap, edit("p1", 2)]);
  });

  it("does not hold the conversation while an edit waits its turn", async () => {
    const run = await followRun({}, PACED);

    await run.show([step(1)], steps(1, 2));
    await run.follower.apply(stateFrame(3, "working"));

    expect(run.calls.at(-1)).toMatchObject({ op: "typing", state: "start" });
  });

  it("edits nothing after the follow closed", async () => {
    const run = await followRun({}, PACED);

    await run.show([step(1)], steps(1, 2));
    run.follower.close();
    expect(vi.getTimerCount()).toBe(0);
    await vi.advanceTimersByTimeAsync(5000);

    expect(run.chat()).toEqual([photo("p1", 1)]);
  });
});
