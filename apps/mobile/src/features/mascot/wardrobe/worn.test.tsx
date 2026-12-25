import { DEFAULT_MASCOT, OUTFITS } from "@gaia/shared/mascot/options";
import { expect, it } from "vitest";
import { firstPageOf, PAGES, pageOfKind, TAB_OF_PAGE } from "./pages";
import { dressedAs, outfitOf, pickedOn, wearing } from "./worn";

const cosy = OUTFITS.find(({ label }) => label === "Cosy");
if (!cosy) throw new Error("the Cosy outfit is gone");
const hats = { tab: "accessories", kind: 0 } as const;

it("says what is picked in words, on every page", () => {
  const koi = { ...DEFAULT_MASCOT, skin: "koi-pond" } as const;
  expect(pickedOn({ tab: "colour" }, DEFAULT_MASCOT)).toBe("Blue");
  expect(pickedOn({ tab: "colour" }, koi)).toBe("Koi pond");
  expect(pickedOn(hats, koi)).toBe("No hat");
  expect(pickedOn(hats, wearing(koi, "headwear", "straw-hat"))).toBe(
    "Straw hat",
  );
  expect(pickedOn({ tab: "eyes" }, koi)).toBe("Smooth eyes, matching colour");
  expect(
    pickedOn(
      { tab: "eyes" },
      { ...koi, eye_style: "pixel", eye_colour: "pink" },
    ),
  ).toBe("Pixel eyes, pink");
  expect(pickedOn({ tab: "looks" }, koi)).toBe("No look picked");
});

it("takes off what an outfit does not have, and keeps the name and the eyes", () => {
  const before = {
    ...wearing(DEFAULT_MASCOT, "gag", "ufo"),
    name: "Moss",
    eye_colour: "pink",
  } as const;
  const after = dressedAs(before, cosy);
  expect(after).toMatchObject({
    name: "Moss",
    eye_colour: "pink",
    skin: "knit",
    headwear: "fisherman-beanie",
    gag: null,
  });
  expect(pickedOn({ tab: "looks" }, after)).toBe("Cosy");
});

it("is no longer that outfit once a part of it is changed", () => {
  const changed = wearing(dressedAs(DEFAULT_MASCOT, cosy), "neckwear", null);
  expect(outfitOf(changed)).toBeUndefined();
});

it("opens on colours, and one swipe at a time leads through every kind to the looks", () => {
  expect(PAGES[0]).toEqual({ tab: "colour" });
  expect(pageOfKind(0)).toBe(1);
  expect(firstPageOf("eyes")).toBe(7);
  expect(TAB_OF_PAGE).toEqual([0, 1, 1, 1, 1, 1, 1, 2, 3]);
});
