import { describe, expect, it } from "vitest";
import type { TimelineStep, ToolTimeline } from "../../api/generated";
import {
  type ConversationView,
  DISPLAY_STATE,
  EMPTY_CONVERSATION_VIEW,
  type LoadingRow,
} from "../../conversation";
import { replyItem, userItem } from "../../conversation/testing";
import {
  finishedPart,
  isAnswering,
  isStepRunning,
  withoutFinishedCall,
} from "./live-steps";

const step = (key: string, data: object, kind = "tool") =>
  ({ key, kind, data }) as unknown as TimelineStep;
const timeline = (...steps: TimelineStep[]): ToolTimeline => ({
  steps,
  cards: [],
  progress: null,
});

const searched = step("a", { tool_name: "web_search_tool", output: "4 pages" });
const reading = step("b", { tool_name: "fetch_webpages", output: null });

describe("the call under way", () => {
  it("is the newest one with no answer yet", () => {
    expect(isStepRunning(timeline(searched, reading))).toBe(true);
    expect(finishedPart(timeline(searched, reading)).steps).toEqual([searched]);
  });

  it("is over once it answered, even with nothing, or failed", () => {
    const empty = step("c", { tool_name: "grep", output: "" });
    const failed = step("d", { tool_name: "grep", output: null, failed: true });
    expect(isStepRunning(timeline(searched, empty))).toBe(false);
    expect(isStepRunning(timeline(searched, failed))).toBe(false);
  });

  it("is never a thought or a helper's work, which show as they go", () => {
    const thought = step("e", { reasoning: "Hmm" });
    const helper = step("f", { tool_calls: [] }, "subagent");
    expect(finishedPart(timeline(searched, thought)).steps).toHaveLength(2);
    expect(finishedPart(timeline(searched, helper)).steps).toHaveLength(2);
  });

  it("is nothing before the first call", () => {
    expect(isStepRunning(timeline())).toBe(false);
  });
});

const making = (bubbles: string[], made: ToolTimeline): ConversationView => ({
  ...EMPTY_CONVERSATION_VIEW,
  display: DISPLAY_STATE.THINKING,
  drafts: [
    {
      attemptId: "a1",
      replyId: null,
      nextIndex: 0,
      content: { bubbles, timeline: made, follow_up_actions: [] },
    },
  ],
});

describe("the line that says what GAIA does", () => {
  it("gives way to the answer, but not while a tool still runs beside it", () => {
    expect(isAnswering(making([" "], timeline()))).toBe(false);
    expect(isAnswering(making(["Hi"], timeline(searched)))).toBe(true);
    expect(isAnswering(making(["Hi"], timeline(searched, reading)))).toBe(
      false,
    );
  });

  it("does not come back between the answer landing and the turn's end", () => {
    const landed = {
      ...EMPTY_CONVERSATION_VIEW,
      display: DISPLAY_STATE.THINKING,
      items: [userItem("m1", 1), replyItem("r1", 2, "Hi", "answered")],
    };
    expect(isAnswering(landed)).toBe(true);
    const asksAgain = {
      ...landed,
      items: [...landed.items, userItem("m2", 3)],
    };
    expect(isAnswering(asksAgain)).toBe(false);
  });

  it("stops naming a call once it is over", () => {
    const row = {
      visible: true,
      status: DISPLAY_STATE.WORKING,
      progress: { message: "Reading" },
    } as LoadingRow;
    const running = making([], timeline(searched, reading));
    expect(withoutFinishedCall(row, running).progress).toBe(row.progress);
    const over = making([], timeline(searched));
    expect(withoutFinishedCall(row, over).progress).toBeNull();
  });
});
