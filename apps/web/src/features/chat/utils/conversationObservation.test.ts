import { describe, expect, test } from "vitest";
import {
  type ConversationSample,
  firstShownAt,
  loadingGaps,
  longestBlindWorkMs,
} from "./conversationObservation";

const sample = (
  t: number,
  loading: string | null,
  contentLength: number,
  shown: string[] = [],
): ConversationSample => ({ t, loading, contentLength, shown });

describe("longestBlindWorkMs", () => {
  test("measures first change to last while no loading row is shown", () => {
    const samples = [
      sample(0, "Working on it", 10),
      sample(100, null, 10),
      sample(200, null, 20),
      sample(300, null, 20),
      sample(400, null, 30),
      sample(500, null, 30),
    ];
    expect(longestBlindWorkMs(samples)).toBe(300);
  });

  test("a reply that lands once as the loading row goes is one interval", () => {
    expect(
      longestBlindWorkMs([
        sample(0, "Working on it", 10),
        sample(100, null, 40),
        sample(200, null, 40),
      ]),
    ).toBe(0);
    expect(
      longestBlindWorkMs([sample(0, null, 10), sample(100, null, 40)]),
    ).toBe(100);
  });

  test("a loading row in between starts a new stretch", () => {
    expect(
      longestBlindWorkMs([
        sample(0, null, 10),
        sample(100, null, 20),
        sample(200, "Working on it", 30),
        sample(300, null, 30),
        sample(400, null, 40),
      ]),
    ).toBe(100);
  });
});

test("loading gaps are the hidden-row samples inside the window", () => {
  const samples = [
    sample(0, null, 0),
    sample(100, "Working on it", 0),
    sample(200, null, 0),
    sample(300, "Working on it", 0),
    sample(400, null, 0),
  ];
  expect(loadingGaps(samples, 100, 300)).toEqual([sample(200, null, 0)]);
});

test("a line is first shown at the reading it appeared in", () => {
  const samples = [
    sample(0, "Working on it", 0),
    sample(100, "Working on it", 5, ["ld-1"]),
    sample(200, null, 9, ["ld-1", "ld-2"]),
  ];
  expect(firstShownAt(samples, "ld-1")).toBe(100);
  expect(firstShownAt(samples, "ld-2")).toBe(200);
  expect(() => firstShownAt(samples, "ld-3")).toThrow("ld-3");
});
