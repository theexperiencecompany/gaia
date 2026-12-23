import { describe, expect, it } from "vitest";
import { describeCron } from "@/features/tasks/model/cronUtils";

describe("describeCron", () => {
  it.each([
    ["0 9 * * 1-5", "At 09:00 AM, Monday through Friday"],
    ["0 17 * * L5", "At 05:00 PM, on the last Friday of the month"],
    ["0 9 * * 2#1", "At 09:00 AM, on the first Tuesday of the month"],
    ["0 9 L * *", "At 09:00 AM, on the last day of the month"],
  ])("reads %s", (cron, said) => {
    expect(describeCron(cron)).toBe(said);
  });

  it("says nothing about what it cannot read", () => {
    expect(describeCron("every now and then")).toBeUndefined();
  });
});
