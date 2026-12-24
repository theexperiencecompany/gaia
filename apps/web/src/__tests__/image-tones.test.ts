import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import {
  renderImageTones,
  treatment,
} from "../../scripts/generate-image-tones.mjs";

const SHEET = path.resolve(
  __dirname,
  "../app/styles/generated/image-tones.css",
);

describe("logos on a light page", () => {
  it("covers every logo file as it is today", async () => {
    expect(readFileSync(SHEET, "utf8")).toBe(await renderImageTones());
  }, 30_000);

  it("inverts a white single-colour logo, like GitHub's", () => {
    expect(treatment({ visible: 0, grey: 1, coverage: 0.4 })).toBe("flip");
  });

  it("draws an edge on a white app tile and leaves its colours alone", () => {
    expect(treatment({ visible: 0.1, grey: 0.88, coverage: 1 })).toBe("edge");
  });

  it("never inverts a pale logo that has a colour of its own", () => {
    expect(treatment({ visible: 0, grey: 0, coverage: 0.5 })).toBeNull();
  });

  it("leaves a logo that already reads alone", () => {
    expect(treatment({ visible: 0.9, grey: 1, coverage: 0.5 })).toBeNull();
  });
});
