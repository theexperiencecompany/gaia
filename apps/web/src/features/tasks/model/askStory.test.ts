import type { AskStep } from "@shared/api/generated";
import { describe, expect, it } from "vitest";

import { askingTask } from "@/__tests__/helpers/askingTask";
import { inShort, storyOf } from "@/features/tasks/model/askStory";

const step = (by: AskStep["by"], did: string, text: string | null = null) =>
  ({ by, did, text, at: "2026-12-26T10:00:00Z" }) as AskStep;

const told = (ask: Parameters<typeof askingTask>[0]) =>
  storyOf(askingTask(ask));

const asked = step("you", "asked GAIA", "Find a venue");

const back = { ...step("you", "asked “Which has wifi?”"), is_talk: true };
const reply = { ...step("gaia", "Only the 8:45."), is_talk: true };

describe("storyOf", () => {
  it("has GAIA reply to what you asked back before the rest of what it has", () => {
    const { before, now } = told({
      story: [asked, back, reply],
      found: "Three flights are left.",
    });
    expect(before).toEqual([asked, back]);
    expect(now).toMatchObject({
      line: "Only the 8:45.",
      note: "Three flights are left.",
    });
  });

  it("only says that GAIA is on it while it looks into what you asked back", () => {
    const story = [asked, back];
    expect(
      told({ story, found: "Three flights are left.", asked_back: "Wifi?" }),
    ).toEqual({
      before: story,
      now: { did: "is looking into it", isBusy: true },
    });
  });

  it("has GAIA say one plain paragraph it found, and shows a longer find by itself", () => {
    const line = "I'd take the **Air**, it lasts 15 hours.";
    expect(told({ story: [asked], found: line }).now).toEqual({
      line: "I'd take the Air, it lasts 15 hours.",
      did: "needs your answer",
    });
    const table = "| A | B |\n|---|---|\n| 1 | 2 |";
    expect(told({ story: [asked], found: table }).now).toEqual({
      did: "needs your answer",
      found: table,
    });
  });

  it("has GAIA say the last thing it told you, whole, when it added nothing since", () => {
    const { before, now } = told({
      story: [asked, step("gaia", "5 answered…", "5 answered so far\n\n- Ana")],
    });
    expect(before).toEqual([asked]);
    expect(now).toMatchObject({ line: "5 answered so far", more: "- Ana" });
  });

  it("keeps that as a step of its own once GAIA says why it asks", () => {
    const story = [asked, step("gaia", "5 answered")];
    const { before, now } = told({ story, because: "Two are free." });
    expect(before).toEqual(story);
    expect(now.line).toBe("Two are free.");
  });
});

describe("inShort", () => {
  it("keeps what began it and what was said since GAIA asked, and nothing between", () => {
    const earlier = step("gaia", "Looked at 12 flights");
    expect(inShort([asked, earlier, back])).toEqual([asked, back]);
    expect(inShort([asked, back, earlier])).toEqual([asked]);
    expect(inShort([])).toEqual([]);
  });
});
