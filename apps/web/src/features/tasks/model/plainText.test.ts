import { describe, expect, it } from "vitest";

import { plainText } from "@/features/tasks/model/plainText";

describe("plainText", () => {
  it.each([
    [
      "Top news:\n\n- **House** voted [331-0](https://x.test/a?b=1)\n- `EIM1` was *halted*",
      "Top news: House voted 331-0 EIM1 was halted",
    ],
    ["# Done\n\n> 3 of 4\n> sent", "Done 3 of 4 sent"],
    ["Sent it to 2 * 3 people", "Sent it to 2 * 3 people"],
    ["", ""],
  ])("reads %j as words", (markdown, words) => {
    expect(plainText(markdown)).toBe(words);
  });
});
