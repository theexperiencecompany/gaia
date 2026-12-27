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

/** What is said of the page besides its pictures. */
export type PageMessage =
  | {
      type: "tab";
      url: string | null;
      title: string | null;
      favicon: string | null;
    }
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

/** A binary message's header, before its pictures are opened. */
export type PictureHeader = PictureSize &
  (
    | { type: "picture" }
    | { type: "patch"; box: Box }
    | { type: "screen"; index: number }
    | {
        type: "hover";
        looks: (Omit<HoverLook, "picture"> & { bytes: number })[];
      }
  );
