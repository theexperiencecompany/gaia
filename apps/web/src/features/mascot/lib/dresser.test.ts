import type { ComposedLook, PictureSlot } from "@shared/mascot/composeLook";
import { DEFAULT_MASCOT, type MascotLook } from "@shared/mascot/options";
import type { MascotPicture } from "@shared/sign-in/mascot.types";
import { beforeEach, expect, it, vi } from "vitest";

const pictureFor =
  vi.fn<
    (look: ComposedLook, slot: PictureSlot) => Promise<MascotPicture | null>
  >();
vi.mock("./pictures", () => ({
  pictureFor: (look: ComposedLook, slot: PictureSlot) => pictureFor(look, slot),
}));

import { createDresser } from "./dresser";

const wear =
  vi.fn<
    (
      look: ComposedLook,
      pictures: ReadonlyMap<PictureSlot, MascotPicture | null>,
    ) => void
  >();
const lookIn = (skin: MascotLook["skin"]): MascotLook => ({
  ...DEFAULT_MASCOT,
  skin,
});

beforeEach(() => {
  vi.clearAllMocks();
  pictureFor.mockResolvedValue(null);
});

it("shows the look picked last, however the pictures arrive", async () => {
  const { promise: arrival, resolve: arrive } =
    Promise.withResolvers<MascotPicture | null>();
  pictureFor.mockImplementation(async (look) =>
    look.pictures.skin[0]?.includes("mint") ? arrival : null,
  );
  const dress = createDresser({ wear });
  const slow = dress(lookIn("mint"));
  expect(await dress(lookIn("cherry"))).toBe(true);
  arrive(null);
  expect(await slow).toBe(false);

  expect(wear).toHaveBeenCalledOnce();
  expect(wear.mock.calls[0][0].pictures.skin).toEqual([
    "skin/cherry/shell.webp",
  ]);
});

it("changes only the pictures that differ, and takes off what is no longer worn", async () => {
  const dress = createDresser({ wear });
  await dress({ ...lookIn("mint"), gag: "rubber-duck" });
  await dress(lookIn("mint"));

  const [, pictures] = wear.mock.calls[1];
  expect([...pictures]).toEqual([["lookTop", null]]);
});

it("tries a picture again after it failed to load", async () => {
  pictureFor.mockRejectedValueOnce(new Error("offline"));
  const dress = createDresser({ wear });
  await expect(dress(lookIn("mint"))).rejects.toThrow("offline");
  await dress(lookIn("mint"));

  expect(wear).toHaveBeenCalledOnce();
});
