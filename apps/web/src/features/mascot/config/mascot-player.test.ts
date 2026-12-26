// @vitest-environment node
import { readFileSync } from "node:fs";
import path from "node:path";
import { gunzipSync } from "node:zlib";
import { expect, it } from "vitest";

const LIBS = path.join(process.cwd(), "../../libs");

/** How the file's own table of contents says a property is stored. */
const STORED_AS = { number: 0, text: 1, float: 2, colour: 3 } as const;
/** Properties from Rive's first versions, which a file uses without listing them. */
const UNLISTED: Record<keyof typeof STORED_AS, readonly number[]> = {
  number: [
    5, 23, 32, 48, 49, 51, 53, 57, 59, 67, 68, 69, 92, 93, 95, 102, 103, 110,
    111, 112, 113, 117, 122, 128, 149, 151, 152, 158,
  ],
  text: [4, 55, 138],
  float: [
    7, 8, 13, 14, 15, 16, 17, 18, 20, 21, 24, 25, 31, 47, 63, 64, 65, 66, 70,
    79, 80, 81, 82, 83, 84, 85, 86, 87, 89, 90, 91, 100, 101, 104, 107, 108,
    109, 115,
  ],
  colour: [37],
};
const PROPERTIES_PER_WORD = 4;
const HEADER = "RIVE";

/** The kinds of object a .riv file holds, by Rive's own numbers. */
function kindsIn(file: Buffer): Set<number> {
  let at = HEADER.length;
  const number = () => {
    let value = 0;
    for (let shift = 0; ; shift += 7) {
      const byte = file[at++];
      value |= (byte & 0x7f) << shift;
      if (byte < 0x80) return value;
    }
  };
  // Two for the version, one for the file's id.
  for (let i = 0; i < 3; i++) number();
  const properties: number[] = [];
  for (let key = number(); key !== 0; key = number()) properties.push(key);
  const storedAs = new Map<number, number>([
    ...UNLISTED.number.map((key) => [key, STORED_AS.number] as const),
    ...UNLISTED.text.map((key) => [key, STORED_AS.text] as const),
    ...UNLISTED.float.map((key) => [key, STORED_AS.float] as const),
    ...UNLISTED.colour.map((key) => [key, STORED_AS.colour] as const),
  ]);
  let word = 0;
  properties.forEach((key, i) => {
    const place = i % PROPERTIES_PER_WORD;
    if (place === 0) {
      word = file.readUInt32LE(at);
      at += 4;
    }
    storedAs.set(key, (word >> (place * 2)) & 3);
  });

  const kinds = new Set<number>();
  while (at < file.length) {
    kinds.add(number());
    for (let key = number(); key !== 0; key = number()) {
      const stored = storedAs.get(key);
      if (stored === undefined) throw new Error(`Unlisted property ${key}`);
      if (stored === STORED_AS.number) number();
      else if (stored === STORED_AS.text) {
        const length = number();
        at += length;
      } else at += 4;
    }
  }
  return kinds;
}

it("knows every kind of object GAIA's animation is made of", () => {
  const animation = gunzipSync(
    readFileSync(path.join(LIBS, "shared/ts/src/sign-in/gaia.riv.gz")),
  );
  const known = readFileSync(
    path.join(LIBS, "mascot-player/used-kinds.txt"),
    "utf8",
  )
    .trim()
    .split("\n")
    .map((line) => Number(line.split(" ")[0]));

  const kinds = [...kindsIn(animation)].sort((a, b) => a - b);

  // The player skips a kind it does not know without a word. See libs/mascot-player/build.sh.
  expect(kinds).toEqual(known);
});
