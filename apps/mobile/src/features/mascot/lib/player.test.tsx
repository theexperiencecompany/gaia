import { readFile } from "node:fs/promises";
import path from "node:path";
import { gunzipSync } from "node:zlib";
import { DEFAULT_MASCOT } from "@gaia/shared/mascot/options";
import type { RiveImage, ViewModelInstance } from "@rive-app/react-native";
import { beforeEach, expect, it, vi } from "vitest";
import { createMascotPlayer } from "./player";

/** Pictures arrive when the test says so, by the words of the path they come from. */
const arrivals = vi.hoisted(() => new Map<string, () => void>());

vi.mock("expo-asset", () => ({ Asset: {} }));
vi.mock("./art", () => ({
  artFile: (path: string) =>
    new Promise((resolve) =>
      arrivals.set(path, () => resolve({ uri: path, hash: path })),
    ),
}));
vi.mock("@rive-app/react-native", () => ({
  RiveFileFactory: {},
  RiveImages: { loadFromURLAsync: async (uri: string) => uri },
}));
vi.mock("../../../../modules/mascot", () => ({
  mascotNative: {
    flatten: async (_key: string, pictures: string[]) => pictures.join(" + "),
  },
}));

type Value = string | number | boolean | RiveImage | undefined;

/** The animated file's settings, as plain values. */
function fakeSettings() {
  const values: Record<string, Value> = {};
  const setting = (name: string) => ({
    set: (value: Value) => {
      values[name] = value;
    },
    setValueAsync: async (value: Value) => {
      values[name] = value;
    },
  });
  const settings = new Proxy({}, { get: () => setting });
  return { values, settings: settings as unknown as ViewModelInstance };
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
const arrive = async (path: string) => {
  arrivals.get(path)?.();
  await settle();
};

beforeEach(() => arrivals.clear());

it("shows the look picked last, even when an earlier one loads after it", async () => {
  const { values, settings } = fakeSettings();
  const player = createMascotPlayer(settings);
  const first = player.setLook({ ...DEFAULT_MASCOT, skin: "violet" });
  const second = player.setLook({ ...DEFAULT_MASCOT, skin: "coral" });
  await settle();

  await arrive("skin/coral/shell.webp");
  await arrive("skin/violet/shell.webp");
  await Promise.all([first, second]);

  expect(values.skin).toBe("skin/coral/shell.webp");
  // Coral's own dark edge, solid.
  expect(values.edgeDark).toBe(0xffca3219);
});

it("takes off what the next look does not wear", async () => {
  const { values, settings } = fakeSettings();
  const player = createMascotPlayer(settings);
  const crowned = player.setLook({ ...DEFAULT_MASCOT, headwear: "crown" });
  await settle();
  await arrive("headwear/crown/top.webp");
  await crowned;
  expect(values).toMatchObject({ lookTop: "headwear/crown/top.webp", hat: 1 });

  await player.setLook(DEFAULT_MASCOT);
  expect(values.lookTop).toBeUndefined();
  expect(values.hat).toBe(0);
});

it("merges what sits in the same place into one picture", async () => {
  const { values, settings } = fakeSettings();
  const player = createMascotPlayer(settings);
  const worn = player.setLook({
    ...DEFAULT_MASCOT,
    earwear: "fox-ears",
    headwear: "beret",
  });
  await settle();
  await arrive("earwear/fox-ears/top.webp");
  await arrive("headwear/beret/top.webp");
  await worn;
  expect(values.lookTop).toBe(
    "earwear/fox-ears/top.webp + headwear/beret/top.webp",
  );
});

it("hides the shine dots of a skin that has none, and lets the glow through", async () => {
  const { values, settings } = fakeSettings();
  const player = createMascotPlayer(settings);
  const worn = player.setLook({ ...DEFAULT_MASCOT, skin: "koi-pond" });
  await settle();
  await arrive("skin/koi-pond/shell.webp");
  await worn;
  expect(values.shineDots).toBe(0);
  expect((values.eyeGlow as number) >>> 24).toBe(140);
});

it("plays the same animation as the sign-in card, unpacked", async () => {
  const app = path.resolve(import.meta.dirname, "../../../..");
  const packed = await readFile(
    path.join(app, "../../libs/shared/ts/src/sign-in/gaia.riv.gz"),
  );
  const own = await readFile(path.join(app, "assets/mascot/gaia.riv"));
  expect(own.equals(gunzipSync(packed))).toBe(true);
});
