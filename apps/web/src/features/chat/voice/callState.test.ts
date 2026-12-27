import { describe, expect, it } from "vitest";
import { type CallSigns, phaseOf, turnsOf } from "./callState";

const segment = (id: string, text: string) => ({ id, text });
const QUIET: CallSigns = {
  canHear: true,
  isCuttingIn: false,
  heard: "",
  isGaiaTalking: false,
  isAtWork: false,
  isAnswerDue: false,
};

describe("turnsOf", () => {
  it("keeps your words in the box until the chat shows them", () => {
    const said = [segment("s1", "Find me a dentist")];
    expect(turnsOf(said, [])).toEqual({
      heard: "Find me a dentist",
      sent: null,
    });
    const message = { id: "m1", text: "Find me a dentist" };
    expect(turnsOf(said, [message])).toEqual({ heard: "", sent: message });
  });

  it("takes several stretches of speech as one message, whatever the spacing and signs", () => {
    const said = [segment("s1", "Find me a dentist,"), segment("s2", "please")];
    const message = { id: "m1", text: "Find me a dentist please." };
    expect(turnsOf(said, [message])).toEqual({ heard: "", sent: message });
  });

  it("leaves what you went on to say after the message in the box", () => {
    const said = [segment("s1", "Yes"), segment("s2", "and call Priya")];
    const message = { id: "m1", text: "Yes" };
    expect(turnsOf(said, [message])).toEqual({
      heard: "and call Priya",
      sent: message,
    });
  });

  it("does not take a message that was typed for something you said", () => {
    const said = [segment("s1", "What about Friday")];
    const typed = { id: "m1", text: "Move it to Monday" };
    expect(turnsOf(said, [typed])).toEqual({
      heard: "What about Friday",
      sent: null,
    });
  });

  it("goes on past a message that did not come from your voice", () => {
    const said = [segment("s1", "What about Friday")];
    const typed = { id: "m1", text: "Move it to Monday" };
    const spoken = { id: "m2", text: "What about Friday" };
    expect(turnsOf(said, [typed, spoken])).toEqual({ heard: "", sent: spoken });
  });

  it("says nothing was sent while a stretch of speech has no words yet", () => {
    expect(turnsOf([segment("s1", "")], [{ id: "m1", text: "Hi" }])).toEqual({
      heard: "",
      sent: null,
    });
  });
});

describe("phaseOf", () => {
  it("is connecting until the microphone is open", () => {
    expect(phaseOf({ ...QUIET, canHear: false, heard: "Hi" })).toBe(
      "connecting",
    );
  });

  it("waits for you when nothing is going on", () => {
    expect(phaseOf(QUIET)).toBe("waiting");
  });

  it("is your turn the moment you talk over GAIA", () => {
    expect(
      phaseOf({ ...QUIET, heard: "wait", isGaiaTalking: true, isAtWork: true }),
    ).toBe("you");
  });

  it("goes from your words to GAIA's voice through work alone, with no gap back to waiting", () => {
    const steps: Partial<CallSigns>[] = [
      { heard: "Find me a dentist" },
      // The message is in the chat; the server has not said yet that GAIA is at work.
      { isAnswerDue: true },
      { isAnswerDue: true, isAtWork: true },
      // The answer is written, and its voice is still being made.
      { isAnswerDue: true },
      { isGaiaTalking: true, isAtWork: true },
      { isGaiaTalking: true },
      {},
    ];
    expect(steps.map((step) => phaseOf({ ...QUIET, ...step }))).toEqual([
      "you",
      "working",
      "working",
      "working",
      "gaia",
      "gaia",
      "waiting",
    ]);
  });

  it("is at work again between two things GAIA says", () => {
    expect(phaseOf({ ...QUIET, isAtWork: true })).toBe("working");
  });
});
