import type { MascotPicture } from "@shared/sign-in/mascot.types";
import { beforeEach, expect, it, vi } from "vitest";

const heldPicture = vi.fn<(src: string) => Promise<MascotPicture>>();
const calendarPicture =
  vi.fn<(date: { day: number; month: string }) => Promise<MascotPicture>>();
vi.mock("./handPictures", () => ({
  appLogo: (src: string) => heldPicture(src),
  paperPicture: (src: string) => heldPicture(src),
  calendarPage: (date: { day: number; month: string }) => calendarPicture(date),
}));

import { createHands, showable } from "./hands";

const picture = (name: string) => ({ name }) as unknown as MascotPicture;
const grip = vi.fn();
const give = vi.fn<(held: MascotPicture | null) => void>();

beforeEach(() => {
  vi.clearAllMocks();
  heldPicture.mockImplementation(async (src) => picture(src));
  calendarPicture.mockImplementation(async ({ day }) => picture(`${day}`));
});

it("holds up the app it works in, and puts it away with the next act", async () => {
  const fill = createHands({ grip, give });
  await fill({ state: "coding", app: "/images/icons/github.webp" });
  expect(give).toHaveBeenLastCalledWith(picture("/images/icons/github.webp"));
  await fill({ state: "thinking" });
  expect(give).toHaveBeenLastCalledWith(null);
});

it("holds the newest logo, however late an older one loads", async () => {
  const { promise, resolve } = Promise.withResolvers<MascotPicture>();
  heldPicture.mockImplementationOnce(() => promise);
  const fill = createHands({ grip, give });
  const slow = fill({ state: "chatting", app: "slack" });
  await fill({ state: "coding", app: "github" });
  resolve(picture("slack"));
  await slow;
  expect(give).toHaveBeenLastCalledWith(picture("github"));
  expect(give).not.toHaveBeenCalledWith(picture("slack"));
});

it("holds a page with the day of the event, in place of the calendar it cannot write on", async () => {
  const meeting = {
    state: "scheduling",
    date: { day: 24, month: "DEC" },
  } as const;
  await createHands({ grip, give })(meeting);
  expect(give).toHaveBeenLastCalledWith(picture("24"));
  expect(showable(meeting).state).toBe("idle");
  expect(showable({ state: "scheduling" }).state).toBe("scheduling");
});
