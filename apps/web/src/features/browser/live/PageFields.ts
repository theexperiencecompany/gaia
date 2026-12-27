import type { BrowserLiveInputMessage } from "@/types/features/browserTaskTypes";
import { asksToPaste, toPageKey } from "../hooks/pageKeys";
import type { PageField } from "./wire.types";

type TextBox = HTMLInputElement | HTMLTextAreaElement;
type Send = (message: BrowserLiveInputMessage) => void;

/** The page's own value is taken once the user has not typed for this long. */
const TYPING_OVER_MS = 900;
/** A box left keeps showing its text until the page's own picture has it. */
const PICTURE_FOLLOWS_MS = 350;
/** iOS zooms into a field with smaller text than this. */
const NO_ZOOM_PX = 16;
/** The box for an editor only the page can draw holds this one character, so an edit is what it gains or loses. */
const PLACEHOLDER = " ";

// The kinds a box may be: an email or number one refuses a caret position, so those stay text with a hint.
const BOX_TYPES = new Set(["password", "search", "tel", "url"]);
const KEYBOARD_FOR: Record<string, string | undefined> = {
  email: "email",
  number: "decimal",
};
const AUTOFILL_FOR: Record<string, string | undefined> = {
  email: "email",
  tel: "tel",
  password: "current-password",
};
/** The kinds of box a person's name on a site is typed in. */
const NAME_TYPES = new Set(["text", "email", "tel"]);
/** In a one-line field these belong to the page: to its form, its list of suggestions, its next field. */
const PAGE_KEYS = new Set(["Enter", "Tab", "Escape", "ArrowUp", "ArrowDown"]);
const KEY_CODES: Record<string, number> = { Backspace: 8, Enter: 13 };

interface Entry {
  box: TextBox;
  field: PageField;
  /** What the page was last told it holds. */
  told: string;
  typedAt: number;
}

/**
 * The page's text fields as real ones, each laid over its picture and dressed as it. The
 * letters show as they are typed, and the device's own caret, keyboard and saved passwords
 * work; what is typed goes to the page a trip later.
 */
export class PageFields {
  private readonly entries = new Map<number, Entry>();
  /** For typing into what the page draws itself, or a frame GAIA cannot see into. */
  private readonly blind = document.createElement("textarea");
  /** Makes a name and its password one sign-in to the device, which offers saved ones for it. */
  private readonly form = document.createElement("form");
  private focusedOnPage: number | null = null;
  private byKey = false;

  constructor(
    private readonly content: HTMLElement,
    private readonly held: HTMLElement,
    private readonly touch: boolean,
    private readonly send: Send,
  ) {
    const { blind } = this;
    this.prepare(blind, "Type into the page");
    blind.tabIndex = -1;
    blind.style.cssText += ";width:1px;height:1px;opacity:0;top:0;left:0";
    blind.addEventListener("input", (e) => this.onBlindInput(e as InputEvent));
    blind.addEventListener("keydown", (e) => {
      if (!PAGE_KEYS.has(e.key) && !e.key.startsWith("Arrow")) return;
      e.preventDefault();
      this.press(e.key, e.keyCode);
    });
    this.form.id = `live-fields-${crypto.randomUUID()}`;
    this.form.addEventListener("submit", (e) => e.preventDefault());
    held.append(blind, this.form);
  }

  /** Whether an element is one of these boxes. */
  owns(target: EventTarget | null): boolean {
    return (
      target === this.blind ||
      [...this.entries.values()].some(({ box }) => box === target)
    );
  }

  clear(): void {
    for (const { box } of this.entries.values()) box.remove();
    this.entries.clear();
    this.focusedOnPage = null;
  }

  update(fields: PageField[]): void {
    const typed = fields.filter((field) => field.kind !== "rich");
    const kept = new Set(typed.map((field) => field.id));
    for (const [id, { box }] of this.entries) {
      if (kept.has(id)) continue;
      box.remove();
      this.entries.delete(id);
    }
    for (const [i, field] of typed.entries()) {
      const entry = this.entryFor(field);
      this.place(entry, field);
      this.offerFilling(entry, typed[i + 1]?.type === "password");
    }
    this.followFocus(fields.find((field) => field.focused)?.id ?? null);
  }

  /** Open the device's keyboard for whatever has the page's focus. */
  openKeyboard(): void {
    this.blind.value = PLACEHOLDER;
    this.blind.setSelectionRange(1, 1);
    this.blind.focus({ preventScroll: true });
  }

  /** The page moved its own caret: a user with a keyboard goes along; a phone opens none unasked. */
  private followFocus(id: number | null): void {
    const before = this.focusedOnPage;
    this.focusedOnPage = id;
    if (this.touch || id === null || id === before) return;
    this.entries.get(id)?.box.focus({ preventScroll: true });
  }

  private entryFor(field: PageField): Entry {
    const known = this.entries.get(field.id);
    if (known) return known;
    const box = document.createElement(
      field.kind === "lines" ? "textarea" : "input",
    );
    this.prepare(box, "Text field on the page");
    const entry: Entry = {
      box,
      field,
      told: "",
      typedAt: Number.NEGATIVE_INFINITY,
    };
    if (box instanceof HTMLInputElement) {
      box.type = BOX_TYPES.has(field.type) ? field.type : "text";
    }
    const keyboard = field.inputmode || KEYBOARD_FOR[field.type];
    if (keyboard) box.inputMode = keyboard;
    box.setAttribute("form", this.form.id);
    box.addEventListener("focus", () => this.dress(entry, true));
    box.addEventListener("blur", () => {
      setTimeout(() => {
        if (document.activeElement !== box) this.dress(entry, false);
      }, PICTURE_FOLLOWS_MS);
    });
    box.addEventListener("keydown", (e) =>
      this.onKey(entry, e as KeyboardEvent, "keyDown"),
    );
    box.addEventListener("keyup", (e) =>
      this.onKey(entry, e as KeyboardEvent, "keyUp"),
    );
    box.addEventListener("input", (e) => this.onInput(entry, e as InputEvent));
    box.addEventListener("compositionend", () => this.tellEdit(entry));
    this.entries.set(field.id, entry);
    return entry;
  }

  /** Say what the device may fill a box with, from what the page says of it and what stands next to it. */
  private offerFilling({ box, field }: Entry, beforePassword: boolean): void {
    // A site may forbid it, or ask for a passkey, which only its own pages can be given.
    const said = field.autocomplete
      .replace(/\b(webauthn|off|on)\b/g, "")
      .trim();
    const isName =
      said === "username" ||
      (beforePassword && NAME_TYPES.has(field.type) && !/code/.test(said));
    const filling = isName ? "username" : said || AUTOFILL_FOR[field.type];
    if (box.getAttribute("autocomplete") === (filling ?? "off")) return;
    box.setAttribute("autocomplete", filling ?? "off");
    box.name = filling ?? "";
  }

  private prepare(box: TextBox, label: string): void {
    box.dataset.live = "field";
    box.spellcheck = false;
    box.autocapitalize = "off";
    box.setAttribute("autocorrect", "off");
    box.setAttribute("aria-label", label);
    // Tab is the page's: it knows which field comes next. A phone has none, only arrows between these.
    box.tabIndex = this.touch ? 0 : -1;
    box.style.cssText =
      "position:absolute;z-index:6;margin:0;border:0;outline:0;resize:none;overflow:hidden;appearance:none;box-sizing:border-box;user-select:text;-webkit-user-select:text;pointer-events:auto";
  }

  private place(entry: Entry, field: PageField): void {
    const { box } = entry;
    const [top, right, bottom, left] = field.borders;
    entry.field = field;
    // Inside the page's own border, which its picture keeps showing.
    Object.assign(box.style, {
      left: `${field.x + left}px`,
      top: `${field.y + top}px`,
      width: `${field.width - left - right}px`,
      height: `${field.height - top - bottom}px`,
      font: field.font,
      letterSpacing: field.spacing,
      textAlign: field.align,
      padding: field.padding,
      borderRadius: field.radius,
    });
    if (this.touch && Number.parseFloat(box.style.fontSize) < NO_ZOOM_PX) {
      box.style.fontSize = `${NO_ZOOM_PX}px`;
    }
    const parent = field.stuck ? this.held : this.content;
    if (box.parentElement !== parent) parent.append(box);
    const typing = performance.now() - entry.typedAt < TYPING_OVER_MS;
    if (field.value !== null && !typing && box.value !== field.value) {
      box.value = field.value;
      entry.told = field.value;
    }
    this.dress(entry, document.activeElement === box);
  }

  /** Show the box's own text and caret while it is typed in; the page's picture shows it otherwise. */
  private dress({ box, field }: Entry, on: boolean): void {
    const shown = on && !!field.paper;
    box.style.color = shown ? field.color : "transparent";
    box.style.caretColor = shown ? field.color : "transparent";
    box.style.background = shown ? field.paper : "transparent";
  }

  private onKey(
    entry: Entry,
    e: KeyboardEvent,
    event: "keyDown" | "keyUp",
  ): void {
    e.stopPropagation();
    this.byKey = false;
    const forPage =
      PAGE_KEYS.has(e.key) &&
      !(entry.field.kind === "lines" && e.key !== "Tab" && e.key !== "Escape");
    if (forPage) e.preventDefault();
    // A phone's keyboard says its keys, then changes them: its edits are told by what they leave.
    else if (this.touch || e.isComposing || e.keyCode === 229) return;
    // Left to the user's own browser, whose edit carries the text.
    if (asksToPaste(e)) return;
    const { key, code, keyCode, modifiers, text } = toPageKey(e);
    this.send({
      type: "key",
      event,
      key,
      code,
      text: event === "keyDown" ? text : undefined,
      windowsVirtualKeyCode: keyCode,
      nativeVirtualKeyCode: keyCode,
      modifiers,
    });
    // Both sides take the same key, so the edit it makes here is not told again.
    this.byKey = event === "keyDown" && !forPage;
    if (this.byKey) entry.typedAt = performance.now();
  }

  private onInput(entry: Entry, e: InputEvent): void {
    entry.typedAt = performance.now();
    if (this.byKey) {
      this.byKey = false;
      entry.told = entry.box.value;
      return;
    }
    if (e.isComposing) return;
    this.tellEdit(entry, e.inputType === "insertFromPaste");
  }

  /** Tell the page what an edit left, as the smallest edit that leaves the same. */
  private tellEdit(entry: Entry, paste = false): void {
    const { box, told, field } = entry;
    const { value } = box;
    if (value === told) return;
    entry.told = value;
    entry.typedAt = performance.now();
    if (value.startsWith(told)) {
      const text = value.slice(told.length);
      this.send({ type: "text", text, field: field.id, paste });
    } else if (told.startsWith(value) && told.length - value.length === 1) {
      this.press("Backspace");
    } else {
      this.send({
        type: "text",
        text: value,
        field: field.id,
        replace: true,
        edited: true,
      });
    }
  }

  private onBlindInput(e: InputEvent): void {
    if (e.isComposing) return;
    const { value } = this.blind;
    if (!value) this.press("Backspace");
    else if (value.length > PLACEHOLDER.length) {
      const paste = e.inputType === "insertFromPaste";
      this.send({ type: "text", text: value.slice(PLACEHOLDER.length), paste });
    }
    this.openKeyboard();
  }

  private press(key: string, keyCode = KEY_CODES[key]): void {
    const stroke = {
      type: "key",
      key,
      code: key,
      windowsVirtualKeyCode: keyCode,
      nativeVirtualKeyCode: keyCode,
    } as const;
    const text = key === "Enter" ? "\r" : undefined;
    this.send({ ...stroke, event: "keyDown", text });
    this.send({ ...stroke, event: "keyUp" });
  }
}
