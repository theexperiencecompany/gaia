import { existsSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { composeStill } from "./composeStill";
import { DEFAULT_MASCOT, EYE_COLOURS, OUTFITS } from "./options";

const PICTURES = new URL("../../../assets/mascot/", import.meta.url).pathname;
const paths = (look: Parameters<typeof composeStill>[0]) =>
  composeStill(look).map(({ path }) => path);

describe("composeStill", () => {
  it("is one picture for a GAIA wearing nothing", () => {
    expect(paths(DEFAULT_MASCOT)).toEqual(["skin/gaia/thumb.webp"]);
  });

  it("puts wings behind the ball and a hat over it, whatever eyes it has", () => {
    const worn = paths({
      ...DEFAULT_MASCOT,
      eye_style: "pixel",
      headwear: "crown",
      companion: "wings",
    });
    expect(worn[0]).toBe("companion/wings/back.webp");
    expect(worn[1]).toBe("skin/gaia/thumb.webp");
    expect(worn.at(-1)).toBe("headwear/crown/top.webp");
  });

  it("does not draw a ringed skin's rings twice", () => {
    expect(paths({ ...DEFAULT_MASCOT, skin: "saturn" })).toEqual([
      "skin/saturn/thumb.webp",
    ]);
  });

  it("paints chosen eyes in their own colour", () => {
    const rim = composeStill({ ...DEFAULT_MASCOT, eye_colour: "pink" }).find(
      ({ path }) => path.endsWith("smooth-rim.webp"),
    );
    expect(rim?.tint).toBe(EYE_COLOURS.find(({ id }) => id === "pink")?.rim);
  });

  it("has every picture it names, for every outfit and both kinds of eyes", () => {
    const named = OUTFITS.flatMap(({ label: _, ...outfit }) =>
      (["smooth", "pixel"] as const).flatMap((eye_style) =>
        paths({ ...outfit, eye_style, eye_colour: "red" }),
      ),
    );
    expect(named.filter((path) => !existsSync(`${PICTURES}${path}`))).toEqual(
      [],
    );
  });
});
