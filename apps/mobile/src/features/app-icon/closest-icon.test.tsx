import { DEFAULT_MASCOT, SKIN_GROUPS } from "@gaia/shared/mascot/options";
import { describe, expect, it } from "vitest";
import { APP_ICONS, OWN_ICON } from "./catalog";
import { closestIcon } from "./closest-icon";

const idFor = (look: Partial<typeof DEFAULT_MASCOT>) =>
  closestIcon({ ...DEFAULT_MASCOT, ...look }).id;

describe("the icon closest to someone's GAIA", () => {
  it("is the app's own for a GAIA nobody changed", () => {
    expect(idFor({})).toBe(OWN_ICON);
  });

  it("has the same skin whenever an everyday icon has it", () => {
    expect(idFor({ skin: "samurai", headwear: "beret" })).toBe("my-samurai");
    expect(idFor({ skin: "rose" })).toBe("my-rose");
  });

  it("goes by what they wear between two with that skin", () => {
    expect(idFor({ skin: "violet", headwear: "crown" })).toBe("my-violet");
    expect(idFor({ skin: "violet", earwear: "studio-headphones" })).toBe(
      "music",
    );
  });

  it("is a holiday's only for a GAIA dressed for it", () => {
    expect(idFor({ headwear: "santa" })).toBe("christmas");
    expect(idFor({ headwear: "crown" })).toBe(OWN_ICON);
    expect(idFor({ skin: "snow" })).toBe("my-snow");
  });

  it("is a near colour for a skin no icon has", () => {
    expect(idFor({ skin: "lavender" })).toBe("my-violet");
    expect(idFor({ skin: "teal" })).toBe("my-mint");
    expect(idFor({ skin: "titanium" })).toBe("my-snow");
    expect(idFor({ skin: "sky" })).toBe(OWN_ICON);
  });

  it("is something for every skin there is", () => {
    const known = new Set(APP_ICONS.map(({ id }) => id));
    for (const skin of SKIN_GROUPS.flatMap(({ skins }) => skins))
      expect(known.has(idFor({ skin }))).toBe(true);
  });
});
