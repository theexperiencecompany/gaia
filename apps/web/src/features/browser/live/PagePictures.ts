import type { Box, PagePicture } from "./wire.types";

/** Screens this far from the user's are let go of. */
const SCREENS_KEPT = 14;
/** A place this near is the same place: scrolling lands between pixels. */
const SAME_PLACE_PX = 1;

type Picture = Extract<PagePicture, { type: "picture" }>;
type Patch = Extract<PagePicture, { type: "patch" }>;
type Screen = Extract<PagePicture, { type: "screen" }>;

function pictureElement(name: string): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  canvas.dataset.live = name;
  canvas.style.cssText =
    "position:absolute;left:0;display:none;pointer-events:none";
  return canvas;
}

/**
 * The page as pictures the user's own browser scrolls: one of the page at rest, kept up to
 * date in place, over pictures of the screens around it. What the page keeps stuck to the
 * screen is lifted off that picture as it starts to move, and stays put above it.
 */
export class PagePictures {
  /** Everything that scrolls with the page. */
  readonly content = document.createElement("div");
  /** What stays where it is on the screen. */
  readonly held = document.createElement("div");
  readonly now = pictureElement("now");

  private readonly pen = this.now.getContext("2d");
  private readonly screens = new Map<number, HTMLImageElement>();
  private stuck: Box[] = [];
  private lifted = false;
  /** The copies of what is stuck, among what else is held there: the fields typed in. */
  private copies: HTMLCanvasElement[] = [];
  /** Where the page stood in the picture shown; null before there is one. */
  shownAt: number | null = null;
  size = { width: 0, height: 0 };

  constructor(private readonly scroller: HTMLElement) {
    this.content.style.cssText = "position:relative;overflow:hidden";
    this.held.style.cssText =
      "position:absolute;inset:0;overflow:hidden;pointer-events:none";
    this.now.style.zIndex = "2";
    this.content.append(this.now);
  }

  /** Picture pixels to a page CSS pixel. */
  get sharpness(): number {
    return this.size.width ? this.now.width / this.size.width : 1;
  }

  /** Whether the picture shown is of where the user is, nothing lifted off it. */
  get atRest(): boolean {
    return this.shownAt !== null && !this.lifted;
  }

  setHeight(height: number): void {
    this.content.style.height = `${height}px`;
  }

  setStuck(boxes: Box[]): void {
    this.stuck = boxes;
  }

  clear(): void {
    for (const screen of this.screens.values()) this.drop(screen);
    this.screens.clear();
    this.putBack();
    this.stuck = [];
    this.shownAt = null;
    this.now.style.display = "none";
  }

  showPicture({ picture, y, width, height }: Picture): void {
    const { now } = this;
    if (now.width !== picture.width || now.height !== picture.height) {
      now.width = picture.width;
      now.height = picture.height;
    }
    this.size = { width, height };
    this.content.style.width = `${width}px`;
    this.pen?.drawImage(picture, 0, 0);
    picture.close();
    this.shownAt = y;
    Object.assign(now.style, {
      display: "block",
      top: `${y}px`,
      width: `${width}px`,
      height: `${height}px`,
    });
    this.putBack();
    this.scrolled();
  }

  showPatch({ picture, y, box }: Patch): void {
    if (this.shownAt === y) {
      const [left, top, width, height] = box.map((v) => v * this.sharpness);
      this.pen?.drawImage(picture, left, top, width, height);
      if (this.lifted) this.cutStuck();
    }
    picture.close();
  }

  showScreen({ picture, index, y, width, height }: Screen): void {
    picture.alt = "";
    picture.draggable = false;
    Object.assign(picture.style, {
      position: "absolute",
      left: "0",
      maxWidth: "none",
      pointerEvents: "none",
      top: `${y}px`,
      width: `${width}px`,
      height: `${height}px`,
      // The page's last screen overlaps the one before it, which is whole.
      zIndex: y === index * height ? "1" : "0",
    });
    const before = this.screens.get(index);
    this.screens.set(index, picture);
    this.content.append(picture);
    if (before) this.drop(before);
    const at = this.scroller.scrollTop / height;
    for (const [i, screen] of this.screens) {
      if (Math.abs(i - at) <= SCREENS_KEPT) continue;
      this.screens.delete(i);
      this.drop(screen);
    }
  }

  /** The user moved the page: what is stuck to the screen leaves its picture. */
  scrolled(): void {
    if (this.shownAt === null || this.lifted) return;
    if (Math.abs(this.scroller.scrollTop - this.shownAt) <= SAME_PLACE_PX)
      return;
    this.lifted = true;
    this.copies = this.stuck.map((box) => this.copy(box));
    this.held.prepend(...this.copies);
    this.cutStuck();
  }

  /** Copy a part of the picture shown, as an element in its place on the screen. */
  copy([x, y, width, height]: Box): HTMLCanvasElement {
    const part = document.createElement("canvas");
    const scale = this.sharpness;
    part.width = Math.max(1, Math.round(width * scale));
    part.height = Math.max(1, Math.round(height * scale));
    part
      .getContext("2d")
      ?.drawImage(
        this.now,
        x * scale,
        y * scale,
        width * scale,
        height * scale,
        0,
        0,
        part.width,
        part.height,
      );
    part.style.cssText = `position:absolute;left:${x}px;top:${y}px;width:${width}px;height:${height}px;pointer-events:none`;
    return part;
  }

  private cutStuck(): void {
    const scale = this.sharpness;
    for (const [x, y, width, height] of this.stuck) {
      this.pen?.clearRect(x * scale, y * scale, width * scale, height * scale);
    }
  }

  private putBack(): void {
    this.lifted = false;
    for (const copy of this.copies) copy.remove();
    this.copies = [];
  }

  private drop(screen: HTMLImageElement): void {
    URL.revokeObjectURL(screen.src);
    screen.remove();
  }
}
