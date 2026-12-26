import { shuffleStarterPrompts } from "@gaia/shared/chat";
import { describe, expect, it } from "vitest";
import { changeLine, dealFrom, turnPage } from "./suggestion-deck";

const all = "abcdefgh"
  .split("")
  .map((prompt) => ({ prompt, icon: "task" as const }));
const words = (shown: readonly { prompt: string }[]) =>
  shown.map(({ prompt }) => prompt).join("");

describe("the suggestions on a new chat", () => {
  it("shows the next three, and the same ones again on the way back", () => {
    const next = turnPage(dealFrom(all), false);
    expect(words(next.shown)).toBe("def");
    expect(words(turnPage(next, true).shown)).toBe("abc");
    expect(words(turnPage(dealFrom(all), true).shown)).toBe("fgh");
  });

  it("changes one line and leaves the others where they are", () => {
    expect(words(changeLine(dealFrom(all), 1).shown)).toBe("adc");
  });

  it("shows every one before any comes back", () => {
    let deck = dealFrom(all);
    const seen = new Set(words(deck.shown));
    for (let turn = 0; turn < all.length - 3; turn += 1) {
      deck = changeLine(deck, turn % 3);
      for (const word of words(deck.shown)) seen.add(word);
    }
    expect(seen.size).toBe(all.length);
  });

  it("has nothing to change to when all of them are on screen", () => {
    const three = dealFrom(all.slice(0, 3));
    expect(turnPage(three, false)).toEqual(three);
    expect(changeLine(three, 0)).toEqual(three);
  });

  it("never offers the same prompt twice", () => {
    const prompts = shuffleStarterPrompts("founder").map((one) => one.prompt);
    expect(new Set(prompts).size).toBe(prompts.length);
    expect(prompts.length).toBeGreaterThan(6);
  });
});
