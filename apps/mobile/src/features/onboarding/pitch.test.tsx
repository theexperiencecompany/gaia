import { needOptions, roleNeedOptions } from "@gaia/shared/onboarding/options";
import { describe, expect, it } from "vitest";
import { pitchFor } from "./pitch";

const NEEDS = [...needOptions, ...Object.values(roleNeedOptions).flat()].map(
  ({ value }) => value,
);
const MOST_WORDS = 6;

describe("how GAIA asks to be hired", () => {
  it.each(NEEDS)("has its own short headline for %s", (need) => {
    const { headline } = pitchFor([need]);
    expect(headline).toBeTruthy();
    expect(headline).not.toBe(pitchFor([]).headline);
    expect(headline.split(" ").length).toBeLessThanOrEqual(MOST_WORDS);
  });

  it("gives no two of them the same one", () => {
    const headlines = NEEDS.map((need) => pitchFor([need]).headline);
    expect(new Set(headlines).size).toBe(NEEDS.length);
  });

  it("answers what they picked first", () => {
    expect(pitchFor(["sales_leads", "inbox"])).toEqual(
      pitchFor(["sales_leads"]),
    );
  });

  it("never says the same thing twice on one screen", () => {
    for (const pitch of [pitchFor([]), pitchFor(["inbox"])])
      expect(new Set(Object.values(pitch)).size).toBe(3);
  });
});
