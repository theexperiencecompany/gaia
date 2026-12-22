import { existsSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { MASCOT_SKINS } from "@/features/mascot/config/lookCatalog";
import {
  ACCESSORY_SLOTS,
  DEFAULT_MASCOT,
  SKIN_GROUPS,
} from "@/features/mascot/config/mascot";
import {
  accessoriesIn,
  accessoryThumb,
  composeLook,
  lookKey,
  skinThumb,
} from "./composeLook";
import { surpriseLook } from "./surpriseLook";

const PUBLIC = new URL("../../../../public", import.meta.url).pathname;
const SKINS = Object.keys(MASCOT_SKINS) as (keyof typeof MASCOT_SKINS)[];

describe("the look catalog", () => {
  it("has every picture it names", () => {
    const named = [
      ...SKINS.flatMap((skin) => [
        skinThumb(skin),
        ...Object.values(
          composeLook({ ...DEFAULT_MASCOT, skin }).pictures,
        ).flat(),
      ]),
      ...ACCESSORY_SLOTS.flatMap(({ slot }) =>
        Object.keys(accessoriesIn(slot)).flatMap((id) => [
          accessoryThumb(slot, id),
          ...Object.values(
            composeLook({ ...DEFAULT_MASCOT, [slot]: id }).pictures,
          ).flat(),
        ]),
      ),
    ];
    const files = named.filter((path) => !path.startsWith("data:"));
    expect(files.filter((path) => !existsSync(`${PUBLIC}${path}`))).toEqual([]);
  });

  it("lists every skin in exactly one group", () => {
    const listed = SKIN_GROUPS.flatMap(({ skins }) => skins);
    expect([...listed].sort()).toEqual([...SKINS].sort());
  });

  it("draws something for every accessory", () => {
    for (const { slot } of ACCESSORY_SLOTS)
      for (const [id, look] of Object.entries(accessoriesIn(slot)))
        expect(look.layers, `${slot} ${id}`).not.toEqual([]);
  });
});

describe("eye colour", () => {
  it("replaces only the eyes of its skin, and is part of the look", () => {
    const plain = composeLook(DEFAULT_MASCOT);
    const pink = composeLook({ ...DEFAULT_MASCOT, eye_colour: "pink" });
    expect(pink.colours.eyeGlow).not.toBe(plain.colours.eyeGlow);
    expect(pink.colours.edgeDark).toBe(plain.colours.edgeDark);
    expect(lookKey({ ...DEFAULT_MASCOT, eye_colour: "pink" })).not.toBe(
      lookKey(DEFAULT_MASCOT),
    );
  });
});

describe("the name badge", () => {
  const wearing = (name: string) => ({
    ...DEFAULT_MASCOT,
    name,
    gag: "name-badge" as const,
  });
  const written = (name: string) =>
    decodeURIComponent(
      composeLook(wearing(name)).pictures.lookTop.at(-1) ?? "",
    );
  const sizeOf = (name: string) =>
    Number(/font-size="([\d.]+)"/.exec(written(name))?.[1]);

  it("says the name the user gave", () => {
    expect(written("Momo")).toContain(">Momo</text>");
    expect(lookKey(wearing("Momo"))).not.toBe(lookKey(wearing("Kiki")));
  });

  it("writes a long name smaller, and markup as text", () => {
    expect(sizeOf("Sir Bartholomew the Third")).toBeLessThan(sizeOf("Momo"));
    expect(written("<b>")).toContain("&#60;b&#62;");
  });

  it("leaves other looks the same whatever the name", () => {
    expect(lookKey({ ...DEFAULT_MASCOT, name: "Momo" })).toBe(
      lookKey(DEFAULT_MASCOT),
    );
  });
});

describe("composeLook", () => {
  it("stacks a hat over ears and a gag over both", () => {
    const { pictures, hasHat } = composeLook({
      ...DEFAULT_MASCOT,
      earwear: "studio-headphones",
      headwear: "beret",
      gag: "rubber-duck",
    });
    expect(pictures.lookTop).toEqual([
      "/images/mascot/earwear/studio-headphones/top.webp",
      "/images/mascot/headwear/beret/top.webp",
      "/images/mascot/gag/rubber-duck/top.webp",
    ]);
    expect(hasHat).toBe(true);
  });

  it("puts the skin's own back nearest the ball", () => {
    const { pictures } = composeLook({
      ...DEFAULT_MASCOT,
      skin: "saturn",
      companion: "wings",
    });
    expect(pictures.lookBack.at(-1)).toBe(
      "/images/mascot/skin/saturn/back.webp",
    );
  });
});

describe("lookKey", () => {
  it("ignores the name and an accessory set to nothing", () => {
    expect(lookKey({ ...DEFAULT_MASCOT, headwear: null })).toBe(
      lookKey(DEFAULT_MASCOT),
    );
  });
});

describe("surpriseLook", () => {
  it("always changes the skin and never piles a gag on a hat", () => {
    for (let tries = 0; tries < 200; tries++) {
      const look = surpriseLook(DEFAULT_MASCOT);
      expect(look.skin).not.toBe(DEFAULT_MASCOT.skin);
      expect(Boolean(look.gag && look.headwear)).toBe(false);
    }
  });
});
