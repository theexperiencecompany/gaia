import { describe, expect, it } from "vitest";

import { cutAtOwn, ownPart, sharedRuns } from "@/features/tasks/model/ownParts";

const letters = [
  ["Ada", "March because of slow exports"],
  ["Ben", "June because of the missing calendar"],
  ["Cleo", "October because of the price"],
].map(
  ([name, why]) =>
    `Hi ${name},\n\nyou left in ${why}. That is fixed now. Another look?\n\nSam`,
);

describe("cutAtOwn", () => {
  it("keeps every character and parts only what the others do not say", () => {
    const runs = cutAtOwn(letters[1], sharedRuns(letters));
    expect(runs.map(({ text }) => text).join("")).toBe(letters[1]);
    const own = runs
      .filter(({ isOwn }) => isOwn)
      .map(({ text }) => text.trim());
    expect(own).toContain("Ben,");
    expect(own.join(" ")).toContain("missing calendar.");
    expect(own.join(" ")).not.toContain("fixed");
  });

  it("marks what changed in a text, up to its first and last word", () => {
    const before = "Use the new logo from Monday. Sam";
    const runs = cutAtOwn(
      "Use the new logo from Tuesday. Sam",
      sharedRuns([before]),
    );
    expect(runs.filter(({ isOwn }) => isOwn).map(({ text }) => text)).toEqual([
      "Tuesday. ",
    ]);
  });
});

describe("ownPart", () => {
  it("says the sentence that differs, past the greeting", () => {
    const isShared = sharedRuns(letters);
    expect(letters.map((letter) => ownPart(letter, isShared))).toEqual([
      "you left in March because of slow exports.",
      "you left in June because of the missing calendar.",
      "you left in October because of the price.",
    ]);
  });

  it("has nothing to say of texts that are the same", () => {
    expect(ownPart("Yes, at 10.", sharedRuns(["Yes, at 10."]))).toBeUndefined();
  });
});
