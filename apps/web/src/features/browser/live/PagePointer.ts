import type { PagePictures } from "./PagePictures";
import type { Box, Hit, HoverLook } from "./wire.types";

/** The page's own picture follows this soon after it says it took a move. */
const PICTURE_FOLLOWS_MS = 120;
/** A look is let go of by now, whatever the page answered. */
const LOOK_KEPT_MS = 1500;
/** The page redraws what the mouse just crossed: that is no change of its looks. */
const JUST_CROSSED_MS = 1200;
const LOOKS_KEPT = 900;

interface Point {
  x: number;
  y: number;
}

/** One line of a link or button, with the mouse on it and off it. */
interface Line {
  box: Box;
  on: ImageBitmap;
  off: HTMLCanvasElement;
}

interface Look {
  lines: Line[];
  stuck: boolean;
  crossedAt: number;
}

const covers = ([x, y, width, height]: Box, at: Point) =>
  at.x >= x && at.x < x + width && at.y >= y && at.y < y + height;

const close = (look: Look) => {
  for (const line of look.lines) line.on.close();
};

/**
 * What the mouse meets on the page, answered here at once: the cursor's shape, and the look
 * of the link or button it is on. The page's own answer follows a trip later and takes over.
 */
export class PagePointer {
  private hits: Hit[] = [];
  private looks: Look[] = [];
  private on: Look | null = null;
  private shown: { elements: HTMLElement[]; move: number } | null = null;
  private at: Point | null = null;
  /** Counts the moves said to the page. */
  move = 0;

  constructor(
    private readonly pictures: PagePictures,
    private readonly scroller: HTMLElement,
  ) {}

  setHits(hits: Hit[]): void {
    this.hits = hits;
    this.point(this.at);
  }

  clear(): void {
    this.hits = [];
    for (const look of this.looks) close(look);
    this.looks = [];
    this.on = null;
    this.cover(null);
  }

  /** Take looks pictured with the page at y. */
  addLooks(looks: HoverLook[], y: number): void {
    if (this.pictures.shownAt !== y || !this.pictures.atRest) {
      for (const { picture } of looks) picture.close();
      return;
    }
    const links = new Map<number, Look>();
    for (const { box, stuck, of, picture } of looks) {
      const [x, top, width, height] = box;
      const look = links.get(of) ?? {
        lines: [],
        stuck,
        crossedAt: Number.NEGATIVE_INFINITY,
      };
      links.set(of, look);
      look.lines.push({
        box: [x, stuck ? top : top + y, width, height],
        on: picture,
        off: this.pictures.copy(box),
      });
    }
    this.looks.push(...links.values());
    for (const old of this.looks.splice(0, this.looks.length - LOOKS_KEPT))
      close(old);
    this.point(this.at);
  }

  /** The page drew itself anew there: what was pictured of it is out of date. */
  redrawn([x, y, width, height]: Box, shownAt: number): void {
    const now = performance.now();
    const redrawn = (look: Look) =>
      look !== this.on &&
      now - look.crossedAt >= JUST_CROSSED_MS &&
      look.lines.some(({ box: [left, down, wide, high] }) => {
        const top = look.stuck ? down : down - shownAt;
        return (
          left <= x + width &&
          left + wide >= x &&
          top <= y + height &&
          top + high >= y
        );
      });
    this.looks = this.looks.filter((look) => {
      if (!redrawn(look)) return true;
      close(look);
      return false;
    });
  }

  /** What is under a point of the screen, the parts stuck to it first. */
  hitAt(at: Point): Hit | undefined {
    const down = { x: at.x, y: at.y + this.scroller.scrollTop };
    const box = ([x, y, width, height]: Hit): Box => [x, y, width, height];
    return (
      this.hits.findLast((hit) => hit[5] && covers(box(hit), at)) ??
      this.hits.findLast((hit) => !hit[5] && covers(box(hit), down))
    );
  }

  /** The mouse is here now, or nowhere; true when it came onto or off a link's look. */
  point(at: Point | null): boolean {
    this.at = at;
    this.scroller.style.cursor = (at && this.hitAt(at)?.[4]) || "default";
    const on = at && this.pictures.atRest ? this.lookAt(at) : null;
    if (on === this.on) return false;
    const left = this.on;
    this.on = on;
    if (on) this.cover(on, "on");
    else if (left && this.looks.includes(left)) this.cover(left, "off");
    return true;
  }

  /** The page has taken the move of this number: its own picture of it is on its way. */
  taken(move: number): void {
    const { shown } = this;
    if (shown && move >= shown.move) {
      setTimeout(() => this.uncover(shown.elements), PICTURE_FOLLOWS_MS);
    }
  }

  /** Forget the look shown over the page: it is about to move, or was pressed. */
  lift(): void {
    this.on = null;
    this.cover(null);
  }

  private lookAt(at: Point): Look | null {
    const down = { x: at.x, y: at.y + this.scroller.scrollTop };
    return (
      this.looks.findLast(({ lines, stuck }) =>
        lines.some(({ box }) => covers(box, stuck ? at : down)),
      ) ?? null
    );
  }

  /** Show a link's look over the page's picture, until the page's own has it. */
  private cover(look: Look | null, side: "on" | "off" = "on"): void {
    for (const element of this.shown?.elements ?? []) element.remove();
    this.shown = null;
    if (!look) return;
    const down = look.stuck ? this.scroller.scrollTop : 0;
    const elements = look.lines.map((line) => {
      const element = document.createElement("canvas");
      element.width = line.on.width;
      element.height = line.on.height;
      element.getContext("2d")?.drawImage(line[side], 0, 0);
      const [x, y, width, height] = line.box;
      element.style.cssText = `position:absolute;z-index:3;left:${x}px;top:${y + down}px;width:${width}px;height:${height}px;pointer-events:none`;
      return element;
    });
    this.pictures.content.append(...elements);
    look.crossedAt = performance.now();
    this.shown = { elements, move: this.move + 1 };
    setTimeout(() => this.uncover(elements), LOOK_KEPT_MS);
  }

  private uncover(elements: HTMLElement[]): void {
    if (this.shown?.elements === elements) this.cover(null);
  }
}
