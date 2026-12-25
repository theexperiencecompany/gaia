import { describe, expect, it } from "vitest";
import type { TimelineStep, ToolTimeline } from "../../api/generated";
import { finishedPart, isStepRunning } from "./live-steps";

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
