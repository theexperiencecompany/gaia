import { composeLook } from "@shared/mascot/composeLook";
import { DEFAULT_MASCOT, type MascotLook } from "@shared/mascot/options";
import type { MascotPicture } from "@shared/sign-in/mascot.types";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const playerPicture = vi.fn<(file: Blob) => Promise<MascotPicture>>();
const drawPicture = vi.fn<() => Promise<MascotPicture>>();
vi.mock("./drawPicture", () => ({
  playerPicture: (file: Blob) => playerPicture(file),
  drawPicture: () => drawPicture(),
}));

import { artFile } from "./artFile";
import { pictureFor } from "./pictures";

const wearing = (worn: Partial<MascotLook>) =>
  composeLook({ ...DEFAULT_MASCOT, ...worn });
const fetched = vi.fn(async (url: string) => new Response(url));

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal("fetch", fetched);
  vi.stubGlobal("createImageBitmap", async () => ({ close: () => undefined }));
  playerPicture.mockResolvedValue({} as MascotPicture);
  drawPicture.mockResolvedValue({} as MascotPicture);
});
afterEach(() => vi.unstubAllGlobals());

it("hands one picture to the player as it was downloaded, without drawing it again", async () => {
  await pictureFor(wearing({ gag: "traffic-cone" }), "lookTop");

  expect(await playerPicture.mock.calls[0][0].text()).toMatch(/top.*\.webp/);
  expect(drawPicture).not.toHaveBeenCalled();
});

it("draws two that share a place into one", async () => {
  await pictureFor(
    wearing({ headwear: "crown", earwear: "fox-ears" }),
    "lookTop",
  );

  expect(drawPicture).toHaveBeenCalledOnce();
  expect(playerPicture).not.toHaveBeenCalled();
});

it("puts on a picture its tab has already downloaded without asking again", async () => {
  await artFile("gag/rubber-duck/top.webp", "low");
  await pictureFor(wearing({ gag: "rubber-duck" }), "lookTop");

  expect(fetched).toHaveBeenCalledOnce();
});

it("downloads a picture again after it was refused", async () => {
  fetched.mockResolvedValueOnce(new Response("", { status: 503 }));
  const look = wearing({ gag: "pigeon" });
  await expect(pictureFor(look, "lookTop")).rejects.toThrow("503");
  await pictureFor(look, "lookTop");

  expect(playerPicture).toHaveBeenCalledOnce();
});
