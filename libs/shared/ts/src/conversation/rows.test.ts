import { describe, expect, it } from "vitest";
import { layOutRows, rowShows, type ShownRow } from "./rows";
import { replyItem, userItem, workItem } from "./testing";

const NONE = { steps: [], cards: [], progress: null };
const THREAD = {
  ...NONE,
  steps: [
    { kind: "tool" as const, key: "tc-c1", data: { tool_call_id: "c1" } },
  ],
};
const CARD = {
  ...NONE,
  cards: [
    {
      key: "screenshot_data-c1",
      after_text: false,
      card: {
        tool_name: "screenshot_data" as const,
        data: { thumbnail: "", width: null, height: null },
      },
    },
  ],
};

const row = (item: Extract<ShownRow, { kind: "item" }>["item"]): ShownRow => ({
  kind: "item",
  item,
  draft: null,
});

describe("whether a GAIA row draws anything, read from its timeline", () => {
  it("draws a reply that has only a tool thread, or only a card", () => {
    const reply = replyItem("r1", 2, "");
    expect(rowShows(row({ ...reply, timeline: THREAD }), false)).toBe(true);
    expect(rowShows(row({ ...reply, timeline: CARD }), false)).toBe(true);
  });

  it("draws nothing for a reply with no text and an empty timeline", () => {
    expect(rowShows(row(replyItem("r1", 2, "")), false)).toBe(false);
  });

  it("draws running work once its timeline has a row", () => {
    const work = workItem("t1", 2, "running");
    expect(rowShows(row(work), false)).toBe(false);
    expect(rowShows(row({ ...work, timeline: THREAD }), false)).toBe(true);
  });

  it("draws a reply whose cards are still streaming into its draft", () => {
    const streaming: ShownRow = {
      kind: "item",
      item: replyItem("r1", 2, ""),
      draft: {
        attemptId: "a1",
        replyId: "r1",
        nextIndex: 1,
        content: {
          bubbles: [],
          tool_data: [],
          timeline: CARD,
          follow_up_actions: [],
        },
      },
    };
    expect(rowShows(streaming, false)).toBe(true);
  });
});

describe("which rows open a new calendar day", () => {
  const NOW = new Date(2026, 10, 26, 18, 0);
  const opens = (rows: ShownRow[]) =>
    layOutRows(rows, { now: NOW }).map(({ day }) => day !== null);
  const at = (id: string, day: number, hour: number): ShownRow =>
    row({
      ...replyItem(id, 2, "hi"),
      at: new Date(2026, 10, day, hour).toISOString(),
    });

  it("names the day above the first row and above each row on a later day", () => {
    const rows = [
      at("a", 24, 9),
      at("b", 24, 23),
      at("c", 25, 0),
      at("d", 26, 8),
    ];
    expect(opens(rows)).toEqual([true, false, true, true]);
  });

  it("reads a row not logged yet as now, so it joins today's rows", () => {
    const draft: ShownRow = {
      kind: "draft",
      draft: {
        attemptId: "x",
        replyId: null,
        nextIndex: 0,
        content: replyItem("r", 2, "writing"),
      },
    };
    expect(opens([at("a", 26, 8), draft])).toEqual([true, false]);
    expect(opens([at("a", 25, 8), draft])).toEqual([true, true]);
    expect(layOutRows([at("a", 25, 8), draft], { now: NOW })[1].day).toBe(NOW);
  });
});

describe("which rows read as one run", () => {
  const NOW = new Date(2026, 10, 26, 18);
  const on = (item: Parameters<typeof row>[0], day: number): ShownRow =>
    row({ ...item, at: new Date(2026, 10, day, 9).toISOString() });
  const runs = (rows: ShownRow[], namesDays = true) =>
    layOutRows(rows, { now: NOW, namesDays }).map(
      ({ isGroupedWithPrev, isGroupedWithNext }) =>
        `${isGroupedWithPrev ? "-" : "["}${isGroupedWithNext ? "-" : "]"}`,
    );

  it("joins neighbours of one side, looking past a row that draws nothing", () => {
    const rows = [
      on(userItem("u1", 1), 26),
      on(replyItem("r1", 2, "one"), 26),
      on(replyItem("empty", 3, ""), 26),
      on(replyItem("r2", 4, "two"), 26),
      on(userItem("u2", 5), 26),
    ];
    expect(runs(rows)).toEqual(["[]", "[-", "-]", "[]"]);
  });

  it("ends a run at a new day, unless the view names no days", () => {
    const rows = [
      on(replyItem("r1", 1, "late"), 25),
      on(replyItem("r2", 2, "early"), 26),
    ];
    expect(runs(rows)).toEqual(["[]", "[]"]);
    expect(runs(rows, false)).toEqual(["[-", "-]"]);
  });
});
