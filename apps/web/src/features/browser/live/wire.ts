/**
 * What the browser host sends of the page itself (apps/api/app/browser_host/live_screen.py):
 * its pictures as binary, and as JSON what this side needs to answer the user with no wait.
 */

/** x, y, width and height in page CSS pixels. */
export type Box = [x: number, y: number, width: number, height: number];

/** A place whose cursor differs from what is around it, measured down the page unless it is stuck to the screen. */
export type Hit = [
  x: number,
  y: number,
  width: number,
  height: number,
  cursor: string,
  stuck: boolean,
  link: boolean,
];

/** A place on the page that takes typing, dressed as the page draws it. */
export interface PageField {
  id: number;
  x: number;
  y: number;
  width: number;
  height: number;
  stuck: boolean;
  focused: boolean;
  /** One line, many, or an editor of the page's own making, which only the page can draw. */
  kind: "line" | "lines" | "rich";
  type: string;
  inputmode: string;
  autocomplete: string;
  /** What it holds; null for a password, which is never read. */
  value: string | null;
  font: string;
  color: string;
  /** The plain colour behind it; empty when there is none to type on. */
  paper: string;
  spacing: string;
  align: string;
  padding: string;
  borders: [top: number, right: number, bottom: number, left: number];
  radius: string;
}

export interface PageLook {
  stuck: Box[];
  hits: Hit[];
  /** Parts on screen that scroll by themselves. */
  scrollers: Box[];
  fields: PageField[];
}

export interface PageTab {
  url: string | null;
  title: string | null;
  favicon: string | null;
}

/** What is said of the page besides its pictures. */
export type PageMessage =
  | ({ type: "tab" } & PageTab)
  /** The page is opening another document; then, once it has, it starts over. */
  | { type: "leaving" }
  | { type: "document" }
  | { type: "height"; height: number }
  /** The page scrolled itself: the user goes along. */
  | { type: "jump"; y: number }
  | { type: "look"; look: PageLook }
  /** The page has taken the mouse's move of this number. */
  | { type: "moved"; move: number };

interface PictureSize {
  seq: number;
  /** The page's own size, whatever the picture's sharpness. */
  width: number;
  height: number;
  /** How far down the page it was taken. */
  y: number;
}

/** How one link or button looks with the mouse on it. */
export interface HoverLook {
  box: Box;
  stuck: boolean;
  /** Which link it is of: one that wraps has a box for each line. */
  of: number;
  picture: ImageBitmap;
}

export type PagePicture = PictureSize &
  (
    | { type: "picture"; picture: ImageBitmap }
    | { type: "patch"; box: Box; picture: ImageBitmap }
    | { type: "screen"; index: number; picture: HTMLImageElement }
    | { type: "hover"; looks: HoverLook[] }
    /** One that would not decode. */
    | { type: "lost" }
  );

type PictureHeader = PictureSize &
  (
    | { type: "picture" }
    | { type: "patch"; box: Box }
    | { type: "screen"; index: number }
    | {
        type: "hover";
        looks: (Omit<HoverLook, "picture"> & { bytes: number })[];
      }
  );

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
