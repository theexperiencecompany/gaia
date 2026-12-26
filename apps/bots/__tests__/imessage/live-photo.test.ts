/** A browser run in iMessage: one app card whose picture and words change, never a second message. */
import type { LivePhotoFrame } from "@gaia/shared/bots";
import { type Content, resolveContents, type Space } from "spectrum-ts";
import type { CustomizedMiniApp } from "spectrum-ts/providers/imessage";
import { describe, expect, it, vi } from "vitest";
import { imessageLivePhotos } from "../../imessage/src/live-photo";

const frame = (n: number, caption: string, page?: string): LivePhotoFrame => ({
  url: `https://heygaia.io/shots/${n}.jpg`,
  caption,
  page,
  download: async () => ({
    data: Buffer.from(`picture ${n}`),
    mime: "image/jpeg",
    filename: `${n}.jpg`,
  }),
});

/** A DM that keeps what was sent to it, the way Spectrum builds it. */
function dm(
  sent: unknown = { id: "card-1", direction: "outbound", content: {} },
) {
  const contents: Content[] = [];
  const send = vi.fn(async (input: Parameters<Space["send"]>[0]) => {
    contents.push(...(await resolveContents([input])));
    return contents.at(-1)?.type === "edit" ? undefined : sent;
  });
  const open = vi.fn(async () => ({ send }) as unknown as Space);
  return { contents, open };
}

function shown(content: Content | undefined) {
  const card = content as unknown as CustomizedMiniApp;
  const { image, ...words } = card.layout;
  return {
    ...words,
    from: card.extensionBundleId,
    image: Buffer.from(image ?? []).toString(),
    opens: card.url,
  };
}

describe("imessageLivePhotos", () => {
  it("sends one card and changes that same card for every page after", async () => {
    const { contents, open } = dm();

    const card = await imessageLivePhotos(open).post(
      "+15550100",
      frame(1, "Comparing flights to Goa", "Flights to Goa · example.com"),
    );
    await card.replace(frame(2, "Checking the cheapest one"));

    expect(open).toHaveBeenCalledWith("+15550100");
    expect(contents.map(({ type }) => type)).toEqual([
      "customized-mini-app",
      "edit",
    ]);
    expect(shown(contents[0])).toEqual({
      // The only extension Photon's shared lines accept a card from.
      from: "codes.photon.Spectrum.MessagesExtension",
      caption: "Comparing flights to Goa",
      subcaption: "Flights to Goa · example.com",
      summary: "Comparing flights to Goa",
      image: "picture 1",
      opens: "https://heygaia.io/shots/1.jpg",
    });
    const edited = contents[1];
    if (edited?.type !== "edit") throw new Error("the card was not edited");
    expect(edited.target).toMatchObject({ id: "card-1" });
    expect(shown(edited.content)).toMatchObject({
      caption: "Checking the cheapest one",
      image: "picture 2",
    });
  });

  it("cuts a long caption on the card and keeps it whole where it is read out", async () => {
    const { contents, open } = dm();
    const long = "Reading every review of the hotel ".repeat(6).trim();

    await imessageLivePhotos(open).post("+15550100", frame(1, long));

    const { caption, summary } = shown(contents[0]);
    expect(caption?.length).toBeLessThanOrEqual(90);
    expect(caption).toMatch(/…$/);
    expect(summary).toBe(long);
  });

  it("says so when iMessage gives back no card, which no later page could then change", async () => {
    const { open } = dm(null);
    await expect(
      imessageLivePhotos(open).post("+15550100", frame(1, "Searching")),
    ).rejects.toThrow("no app card");
  });
});
