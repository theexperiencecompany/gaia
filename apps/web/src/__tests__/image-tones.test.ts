import { readFileSync } from "node:fs";
import { logoToneOf } from "@shared/icons";
import { describe, expect, it } from "vitest";
import {
  renderImageTones,
  treatment,
} from "../../scripts/generate-image-tones.mjs";

describe("logos on a light page", () => {
  it("covers every logo file as it is today", async () => {
    for (const [file, content] of Object.entries(await renderImageTones()))
      expect(readFileSync(file, "utf8")).toBe(content);
  }, 30_000);

  it("draws no edge round a light but vivid logo, like Google Meet's yellow", () => {
    expect(logoToneOf("/images/icons/googlemeet.webp")).toBeUndefined();
    expect(logoToneOf("/images/icons/notion.webp")).toBe("edge");
  });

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
