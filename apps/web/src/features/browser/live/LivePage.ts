import type {
  BrowserLiveInputMessage,
  BrowserMouseMessage,
} from "@/types/features/browserTaskTypes";
import { asksToPaste, toModifiers, toPageKey } from "../hooks/pageKeys";
import { PageFields } from "./PageFields";
import { PagePictures } from "./PagePictures";
import { PagePointer } from "./PagePointer";
import type { Box, PageLook, PageMessage, PagePicture } from "./wire.types";

const BUTTONS = ["left", "middle", "right"] as const;
/** The least time between two moves or wheels told to the page. */
const TOLD_EVERY_MS = 33;
/** And between two places the user has scrolled to. */
const SCROLL_TOLD_EVERY_MS = 45;
/** A finger that went this far is no tap, and this much more sideways than down scrolls sideways. */
const DRAG_PX = 10;
const SIDEWAYS = 1.5;
const TAP_SHOWN_MS = 140;
const TAP_FADES_MS = 280;
/** Keys that scroll the page here, unless they are typed into something on it. */
const SCROLL_KEYS = new Set([
  " ",
  "ArrowUp",
  "ArrowDown",
  "PageUp",
  "PageDown",
  "Home",
  "End",
]);
const NO_LOOK: PageLook = { stuck: [], hits: [], scrollers: [], fields: [] };

interface Point {
  x: number;
  y: number;
}

export interface LivePageOptions {
  touch: boolean;
  send: (message: BrowserLiveInputMessage) => void;
  /** The page has another size, in CSS pixels, or its first. */
  onSize: (width: number, height: number) => void;
  /** Something that opens another page was pressed: say so before the page can. */
  onOpening: () => void;
  /** The next page has drawn. */
  onOpened: () => void;
}

/**
 * GAIA's browser page, used as if it were in the user's own browser. Their browser scrolls
 * it, over pictures; the cursor, a link's look and typing change here first; and what they
 * do goes to the real page, whose own pictures follow.
 */
export class LivePage {
  /** The page at its own size; whoever shows it scales it to fit. */
  readonly root = document.createElement("div");
  /** Laid over the page where it stood when its controls were read. */
  readonly controls = document.createElement("div");

  private readonly scroller = document.createElement("div");
  private readonly pictures = new PagePictures(this.scroller);
  private readonly pointer = new PagePointer(this.pictures, this.scroller);
  private readonly fields: PageFields;
  private readonly stop = new AbortController();
  private look = NO_LOOK;
  /** The next page is opening: the last one stays up until it draws. */
  private changing = false;
  /** How tall the host says the page is; 0 until it has. */
  private height = 0;
  private driven = false;
  private toldY = 0;
  private toldScrollAt = 0;
  private scrollTimer: ReturnType<typeof setTimeout> | undefined;
  private mouse: Point | null = null;
  private pressed = false;
  private pointTimer: ReturnType<typeof setTimeout> | undefined;
  private pointedAt = 0;
  private wheel: { at: Point; dx: number; dy: number } | null = null;
  /** The user pressed something only the page can type into. */
  private typesOnPage = false;
  /** Pictures decode side by side and land in the order they were sent. */
  private line = Promise.resolve();

  constructor(private readonly options: LivePageOptions) {
    this.fields = new PageFields(
      this.pictures.content,
      this.pictures.held,
      options.touch,
      options.send,
    );
    // The page's own colours, whatever this device's: a dark mode laid over it would turn only its fields.
    this.root.style.cssText =
      "color-scheme:only light;position:absolute;top:0;left:0;transform-origin:0 0;overflow:hidden;visibility:hidden";
    this.scroller.dataset.live = "page";
    this.scroller.setAttribute("aria-label", "Live browser page");
    this.scroller.style.cssText =
      "position:absolute;inset:0;overflow:hidden;outline:0;overscroll-behavior:contain;scrollbar-width:none;user-select:none;-webkit-user-select:none;-webkit-tap-highlight-color:transparent;touch-action:pan-y pinch-zoom";
    this.controls.style.cssText =
      "position:absolute;left:0;z-index:7;pointer-events:none";
    this.scroller.append(this.pictures.content);
    this.pictures.content.append(this.controls);
    this.root.append(this.scroller, this.pictures.held);
    this.listen();
  }

  /** Whether what the user does reaches the page. */
  setDriven(driven: boolean): void {
    this.driven = driven;
    this.scroller.style.overflowY = driven ? "scroll" : "hidden";
    this.scroller.tabIndex = driven ? 0 : -1;
    this.root.style.pointerEvents = driven ? "auto" : "none";
    if (!driven) {
      this.pointer.clear();
      this.fields.clear();
    }
  }

  /** Take one picture or message from the host, after all those before it. */
  take(message: PageMessage | Promise<PagePicture>): void {
    this.line = this.line
      .then(async () => {
        const opened = await message;
        if (this.stop.signal.aborted) return;
        if ("seq" in opened) this.show(opened);
        else this.hear(opened);
      })
      .catch((error: unknown) => {
        // The next one still lands: a page half wrong for a moment beats one that stops.
        console.error("Live page message not shown", error);
      });
  }

  /** Forget the page: another connection sends all of it again. */
  reset(): void {
    this.changing = true;
    this.height = 0;
  }

  destroy(): void {
    this.stop.abort();
    clearTimeout(this.scrollTimer);
    clearTimeout(this.pointTimer);
    this.pictures.clear();
    this.pointer.clear();
    this.root.remove();
  }

  openKeyboard(): void {
    this.fields.openKeyboard();
  }

  /** The page's size in CSS pixels. */
  get size() {
    return this.pictures.size;
  }

  placeControls(y: number): void {
    const { width, height } = this.pictures.size;
    Object.assign(this.controls.style, {
      top: `${y}px`,
      width: `${width}px`,
      height: `${height}px`,
    });
  }

  private hear(message: PageMessage): void {
    switch (message.type) {
      case "document":
        this.reset();
        break;
      case "height":
        this.height = message.height;
        // The last page keeps its own while it is still the one shown.
        if (!this.changing) this.pictures.setHeight(message.height);
        break;
      case "jump":
        this.toldY = message.y;
        this.scroller.scrollTop = message.y;
        break;
      case "look":
        if (!this.driven) break;
        this.look = message.look;
        this.pictures.setStuck(message.look.stuck);
        this.pointer.setHits(message.look.hits);
        this.fields.update(message.look.fields);
        break;
      case "moved":
        this.pointer.taken(message.move);
        break;
      default:
        break;
    }
  }

  private show(message: PagePicture): void {
    if (message.type !== "hover" && message.type !== "lost")
      this.arrive(message);
    switch (message.type) {
      case "picture":
        this.pictures.showPicture(message);
        break;
      case "patch":
        this.pictures.showPatch(message);
        this.pointer.redrawn(message.box, message.y);
        break;
      case "screen":
        this.pictures.showScreen(message);
        break;
      case "hover":
        this.pointer.addLooks(message.looks, message.y);
        break;
    }
    this.options.send({ type: "drawn", seq: message.seq });
  }

  /** The first picture of a new page, or of a page of another size, takes the last one's place. */
  private arrive({ width, height }: { width: number; height: number }): void {
    const { size } = this.pictures;
    const first = size.width === 0;
    if (this.changing) {
      this.changing = false;
      this.typesOnPage = false;
      this.look = NO_LOOK;
      this.pictures.clear();
      this.pointer.clear();
      this.fields.clear();
      this.pictures.setHeight(this.height || height);
      this.toldY = 0;
      this.scroller.scrollTop = 0;
      this.options.onOpened();
    }
    if (!first && size.width === width && size.height === height) return;
    if (!first) this.pictures.clear();
    this.pictures.size = { width, height };
    this.root.style.width = `${width}px`;
    this.root.style.height = `${height}px`;
    this.root.style.visibility = "visible";
    this.options.onSize(width, height);
  }

  // --- what the user does

  private listen(): void {
    const { signal } = this.stop;
    const { root, scroller } = this;
    const on = <K extends keyof HTMLElementEventMap>(
      type: K,
      hear: (e: HTMLElementEventMap[K]) => void,
      passive?: boolean,
    ) =>
      root.addEventListener(
        type,
        (e) => {
          if (this.driven && this.isPage(e.target)) hear(e);
        },
        { signal, passive },
      );
    scroller.addEventListener("scroll", () => this.onScroll(), { signal });
    on("wheel", (e) => this.onWheel(e), false);
    on("keydown", (e) => this.onKey(e, "keyDown"));
    on("keyup", (e) => this.onKey(e, "keyUp"));
    on("paste", (e) => this.onPaste(e));
    // Safari pastes outside a field only where this is cancelled.
    root.addEventListener(
      "beforepaste",
      (e) => !this.fields.owns(e.target) && e.preventDefault(),
      { signal },
    );
    on("contextmenu", (e) => e.preventDefault());
    if (this.options.touch) {
      this.listenToFingers(on);
      return;
    }
    on("mousemove", (e) => this.onMove(e));
    on("mouseleave", () => this.onLeave());
    on("mousedown", (e) => this.onPress(e));
    // Wherever it is let go of, the page must hear it.
    window.addEventListener("mouseup", (e) => this.onRelease(e), { signal });
  }

  private listenToFingers(
    on: <K extends keyof HTMLElementEventMap>(
      type: K,
      hear: (e: HTMLElementEventMap[K]) => void,
      passive?: boolean,
    ) => void,
  ): void {
    let from: Point = { x: 0, y: 0 };
    let drag: "page" | "part" | "sideways" | null = null;
    on(
      "touchstart",
      (e) => {
        from = this.toPage(e.touches[0]);
        drag = this.inScroller(from) ? "part" : null;
      },
      true,
    );
    on(
      "touchmove",
      (e) => {
        if (e.touches.length !== 1) return;
        const to = this.toPage(e.touches[0]);
        const dx = from.x - to.x;
        const dy = from.y - to.y;
        if (!drag && Math.hypot(dx, dy) > DRAG_PX) {
          drag =
            Math.abs(dx) > Math.abs(dy) * SIDEWAYS || !this.scrolls()
              ? "sideways"
              : "page";
        }
        if (drag !== "part" && drag !== "sideways") return;
        // The page's own part to scroll, not this browser's.
        if (e.cancelable) e.preventDefault();
        this.turnWheel(to, dx, drag === "part" || !this.scrolls() ? dy : 0);
        from = to;
      },
      false,
    );
    on("click", (e) => {
      const at = this.toPage(e);
      this.markTap(at);
      const press = {
        type: "mouse",
        ...at,
        button: "left",
        clickCount: 1,
      } as const;
      this.options.send({ ...press, event: "mousePressed", buttons: 1 });
      this.options.send({ ...press, event: "mouseReleased", buttons: 0 });
      this.pressing(at, e.target);
      if (this.typesOnPage) this.fields.openKeyboard();
      else if (!this.fields.owns(e.target)) this.blurField();
    });
  }

  /** Whether an event is the page's: one on a control laid over it is the device's own to answer. */
  private isPage(target: EventTarget | null): boolean {
    return (
      this.fields.owns(target) ||
      (target instanceof Node && !this.controls.contains(target))
    );
  }

  private toPage(e: { clientX: number; clientY: number }): Point {
    const box = this.root.getBoundingClientRect();
    const scale = box.width / (this.pictures.size.width || box.width) || 1;
    return {
      x: Math.round((e.clientX - box.left) / scale),
      y: Math.round((e.clientY - box.top) / scale),
    };
  }

  private scrolls(): boolean {
    return this.scroller.scrollHeight > this.scroller.clientHeight + 1;
  }

  private inScroller(at: Point): boolean {
    const over = ([x, y, width, height]: Box) =>
      at.x >= x && at.x < x + width && at.y >= y && at.y < y + height;
    return this.pictures.atRest && this.look.scrollers.some(over);
  }

  private onScroll(): void {
    this.pictures.scrolled();
    if (!this.pictures.atRest) this.pointer.lift();
    clearTimeout(this.scrollTimer);
    if (performance.now() - this.toldScrollAt >= SCROLL_TOLD_EVERY_MS)
      this.tellScroll();
    // The last place always gets there.
    this.scrollTimer = setTimeout(
      () => this.tellScroll(),
      SCROLL_TOLD_EVERY_MS,
    );
  }

  private tellScroll(): void {
    const y = Math.round(this.scroller.scrollTop);
    this.toldScrollAt = performance.now();
    if (y === this.toldY || !this.driven) return;
    this.toldY = y;
    this.options.send({ type: "scroll", y });
  }

  private onWheel(e: WheelEvent): void {
    // A pinch is the user's own browser's to zoom.
    if (e.ctrlKey) return;
    const at = this.toPage(e);
    const sideways = Math.abs(e.deltaX) > Math.abs(e.deltaY);
    if (!sideways && this.scrolls() && !this.inScroller(at)) return;
    e.preventDefault();
    this.turnWheel(at, e.deltaX, sideways && this.scrolls() ? 0 : e.deltaY);
  }

  private turnWheel(at: Point, dx: number, dy: number): void {
    if (this.wheel) {
      this.wheel.dx += dx;
      this.wheel.dy += dy;
      return;
    }
    this.wheel = { at, dx, dy };
    setTimeout(() => {
      const { wheel } = this;
      this.wheel = null;
      if (!wheel) return;
      this.options.send({
        type: "mouse",
        event: "mouseWheel",
        ...wheel.at,
        deltaX: wheel.dx,
        deltaY: wheel.dy,
      });
    }, TOLD_EVERY_MS);
  }

  private onMove(e: MouseEvent): void {
    this.mouse = this.toPage(e);
    const crossed = !this.pressed && this.pointer.point(this.mouse);
    clearTimeout(this.pointTimer);
    const tell = () => this.tellMove(e);
    if (crossed || performance.now() - this.pointedAt >= TOLD_EVERY_MS) tell();
    else this.pointTimer = setTimeout(tell, TOLD_EVERY_MS);
  }

  private onLeave(): void {
    this.mouse = null;
    this.pointer.point(null);
    clearTimeout(this.pointTimer);
    // Off the page, so nothing on it stays pointed at.
    if (!this.pressed) this.sendMove({ x: -1, y: -1 }, {});
  }

  private tellMove(e: MouseEvent): void {
    if (!this.mouse) return;
    this.sendMove(this.mouse, {
      buttons: e.buttons,
      button: this.pressed ? "left" : undefined,
      modifiers: toModifiers(e),
    });
  }

  private sendMove(at: Point, held: Partial<BrowserMouseMessage>): void {
    this.pointedAt = performance.now();
    this.pointer.move += 1;
    this.options.send({
      type: "mouse",
      event: "mouseMoved",
      ...at,
      ...held,
      move: this.pointer.move,
    });
  }

  private onPress(e: MouseEvent): void {
    const at = this.toPage(e);
    if (!this.fields.owns(e.target)) {
      e.preventDefault();
      this.scroller.focus({ preventScroll: true });
    }
    clearTimeout(this.pointTimer);
    this.pressed = true;
    this.sendButton("mousePressed", at, e);
    if (e.button === 0) this.pressing(at, e.target);
  }

  private onRelease(e: MouseEvent): void {
    if (!this.pressed) return;
    this.pressed = false;
    this.sendButton("mouseReleased", this.toPage(e), e);
  }

  private sendButton(
    event: "mousePressed" | "mouseReleased",
    at: Point,
    e: MouseEvent,
  ): void {
    this.options.send({
      type: "mouse",
      event,
      ...at,
      button: BUTTONS[e.button] ?? "left",
      buttons: e.buttons,
      clickCount: e.detail || 1,
      modifiers: toModifiers(e),
    });
  }

  /** Note what a press landed on: a link opens a page, an editor takes the keys from now on. */
  private pressing(at: Point, target: EventTarget | null): void {
    const down = at.y + this.scroller.scrollTop;
    this.typesOnPage =
      !this.fields.owns(target) &&
      this.look.fields.some(
        (field) =>
          field.kind === "rich" &&
          at.x >= field.x &&
          at.x < field.x + field.width &&
          (field.stuck ? at.y : down) >= field.y &&
          (field.stuck ? at.y : down) < field.y + field.height,
      );
    if (this.pointer.hitAt(at)?.[6]) this.options.onOpening();
  }

  private blurField(): void {
    const { activeElement } = document;
    if (activeElement instanceof HTMLElement && this.fields.owns(activeElement))
      activeElement.blur();
  }

  /** Darken what was tapped for a moment, as a phone's own browser does. */
  private markTap(at: Point): void {
    const hit = this.pointer.hitAt(at);
    if (hit?.[4] !== "pointer") return;
    const [x, y, width, height, , stuck] = hit;
    const mark = document.createElement("div");
    const top = stuck ? y + this.scroller.scrollTop : y;
    mark.style.cssText = `position:absolute;z-index:8;left:${x}px;top:${top}px;width:${width}px;height:${height}px;border-radius:4px;background:var(--color-ink);opacity:0.12;pointer-events:none;transition:opacity ${TAP_FADES_MS}ms`;
    this.pictures.content.append(mark);
    setTimeout(() => {
      mark.style.opacity = "0";
    }, TAP_SHOWN_MS);
    setTimeout(() => mark.remove(), TAP_SHOWN_MS + TAP_FADES_MS);
  }

  private onKey(e: KeyboardEvent, event: "keyDown" | "keyUp"): void {
    // A field says its own keys; pasting is the user's own browser's, whose paste event carries the text.
    if (this.fields.owns(e.target) || asksToPaste(e)) return;
    const scrolling = SCROLL_KEYS.has(e.key) && !e.shiftKey;
    if (scrolling && !this.typesOnPage && this.scrolls()) return;
    e.preventDefault();
    const { key, code, keyCode, modifiers, text } = toPageKey(e);
    this.options.send({
      type: "key",
      event,
      key,
      code,
      text: event === "keyDown" ? text : undefined,
      windowsVirtualKeyCode: keyCode,
      nativeVirtualKeyCode: keyCode,
      modifiers,
    });
  }

  private onPaste(e: ClipboardEvent): void {
    if (this.fields.owns(e.target)) return;
    e.preventDefault();
    const text = e.clipboardData?.getData("text/plain");
    if (text) this.options.send({ type: "text", text, paste: true });
  }
}
