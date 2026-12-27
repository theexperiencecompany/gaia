/** Opens the pictures the browser host sends (wire.types.ts). */

import type { PagePicture, PictureHeader } from "./wire.types";

const LENGTH_BYTES = 4;

const jpeg = (bytes: BlobPart) => new Blob([bytes], { type: "image/jpeg" });

/** Decode one binary message: the header's length, the header, then its picture or pictures. */
export async function openPicture(message: ArrayBuffer): Promise<PagePicture> {
  const length = new DataView(message).getUint32(0);
  const header = JSON.parse(
    new TextDecoder().decode(new Uint8Array(message, LENGTH_BYTES, length)),
  ) as PictureHeader;
  const body = new Uint8Array(message, LENGTH_BYTES + length);
  try {
    return await decode(header, body);
  } catch {
    // Still told as drawn: the host holds the next ones until it hears of this.
    return { ...header, type: "lost" };
  }
}

async function decode(
  header: PictureHeader,
  body: Uint8Array<ArrayBuffer>,
): Promise<PagePicture> {
  switch (header.type) {
    case "hover": {
      let from = 0;
      const looks = await Promise.all(
        header.looks.map(async ({ bytes, ...look }) => {
          const part = body.subarray(from, from + bytes);
          from += bytes;
          return { ...look, picture: await createImageBitmap(jpeg(part)) };
        }),
      );
      return { ...header, looks };
    }
    case "screen": {
      // An image element, not a canvas: a phone keeps a dozen of them without running out.
      const picture = new Image();
      picture.src = URL.createObjectURL(jpeg(body));
      await picture.decode();
      return { ...header, picture };
    }
    default:
      return { ...header, picture: await createImageBitmap(jpeg(body)) };
  }
}
