import type { AskWays, TaskAskResponse } from "@shared/api/generated";
import { describe, expect, it } from "vitest";
import { waysFor } from "@/features/tasks/dev/flows/ways";
import FROM_THE_API from "@/features/tasks/dev/flows/ways.fixture.json";

/** Written by the API's own test_ask_ways.py, which fails when it says something else. */
const CASES = FROM_THE_API as unknown as {
  name: string;
  ask: Omit<TaskAskResponse, "ways">;
  ways: Pick<AskWays, "buttons" | "field">;
}[];

describe("waysFor", () => {
  it.each(CASES)("answers $name as the API does", ({ ask, ways }) => {
    const { buttons, field } = waysFor(ask);
    expect({ buttons, field }).toEqual(ways);
  });
});
