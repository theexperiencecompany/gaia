import { describe, expect, it } from "vitest";
import { type Moment, openingFor } from "./moments";

const on = (time: string, day = "2026-12-24") => new Date(`${day}T${time}:00`);
const review: Moment = {
  kind: "event",
  title: "Design review",
  starts_at: "2026-12-24T15:00:00",
  ends_at: "2026-12-24T15:45:00",
};

describe("how a new chat opens", () => {
  it.each([
    ["04:59", "asleep"],
    ["05:00", "morningBrief"],
    ["12:00", "idle"],
    ["17:00", "reading"],
    ["22:00", "asleep"],
  ])("goes by the clock when nothing is known: %s", (time, state) => {
    expect(openingFor(null, on(time), "Ada").activity.state).toBe(state);
  });

  it("greets without a name until it knows one", () => {
    expect(openingFor(null, on("14:00"), undefined).greeting).toBe(
      "Good afternoon",
    );
  });

  it("counts down to a meeting and offers to prepare for it", () => {
    const { line, activity, suggestions } = openingFor(
      review,
      on("14:50"),
      "Ada",
    );
    expect(line).toBe("In 10 minutes.");
    expect(activity.date).toEqual({ day: 24, month: "DEC" });
    expect(suggestions[0]?.prompt).toBe("Prep me for Design review");
  });

  it("says a meeting is on once it started, and lets go of it when it ends", () => {
    expect(openingFor(review, on("15:00"), "Ada").line).toBe(
      "Design review is on now.",
    );
    expect(openingFor(review, on("15:45"), "Ada").greeting).toBe(
      "Good afternoon, Ada",
    );
  });

  it("names who waits only when it is known", () => {
    const from = (sender: string | null, count: number) =>
      openingFor({ kind: "mail", sender, count }, on("11:00"), "Ada");
    expect(from("Sam", 2)).toMatchObject({
      greeting: "Sam is waiting on you",
      line: "1 more email needs a reply.",
    });
    expect(from("Sam", 1).line).toBeNull();
    expect(from(null, 4).greeting).toBe("4 emails need a reply");
  });
});
