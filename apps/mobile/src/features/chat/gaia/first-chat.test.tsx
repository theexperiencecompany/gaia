import { describe, expect, it } from "vitest";
import { answered, asked } from "../dev/made-up-rows";
import { tapOnFirstChip } from "./first-chat";

const OPENING = [
  answered("welcome", ["You're in."]),
  answered("question", ["What's first?"], {
    followUps: ["Sort my inbox", "Otra cosa"],
  }),
];

describe("a chip in the chat onboarding opens", () => {
  it("starts the job it names", () => {
    expect(tapOnFirstChip("Sort my inbox", OPENING)).toBe("send");
  });

  it("only asks for their words when it is the last one, in any language", () => {
    expect(tapOnFirstChip("Otra cosa", OPENING)).toBe("ask");
  });

  it("fills the message box once they said something", () => {
    const rows = [...OPENING, asked("1", "Hello")];
    expect(tapOnFirstChip("Sort my inbox", rows)).toBe("fill");
  });
});
