import { expect, it } from "vitest";
import { examplesFor } from "./example-notifications";

it("shows theirs first, and never the same one twice", () => {
  const examples = examplesFor(["calendar", "inbox"], true);
  expect(examples[0]).toMatch(/Design review/);
  expect(examples[1]).toMatch(/Sam replied/);
  expect(examples[2]).toMatch(/Found 4/);
  expect(new Set(examples).size).toBe(examples.length);
});

it("has enough to stack for someone whose needs have no example", () => {
  expect(
    examplesFor(["founder_competitors"], false).length,
  ).toBeGreaterThanOrEqual(4);
});
