import { type RefObject, useCallback, useEffect, useRef } from "react";
import type {
  BrowserLiveInputMessage,
  BrowserTypingField,
} from "@/types/features/browserTaskTypes";
import { toModifiers } from "./pageKeys";
import type { LivePoint } from "./useLiveInput";

// The hidden keyboard input holds this one character, so whatever it gains or
// loses after an edit is exactly what the user typed or erased.
const KEYBOARD_PLACEHOLDER = " ";

// Keys that move around the page and type nothing: a hardware keyboard's, since a phone's own has none.
const NAVIGATION_KEYS = new Set([
  "ArrowLeft",
  "ArrowRight",
  "ArrowUp",
  "ArrowDown",
  "Home",
  "End",
  "PageUp",
  "PageDown",
  "Tab",
  "Escape",
]);

type Send = (msg: BrowserLiveInputMessage) => void;

// What a field asks of the phone when its page gives no hint beyond its type.
const TYPE_HINTS: Record<
  string,
  { inputMode: string; autocomplete: string } | undefined
> = {
  email: { inputMode: "email", autocomplete: "email" },
  tel: { inputMode: "tel", autocomplete: "tel" },
  number: { inputMode: "decimal", autocomplete: "off" },
  url: { inputMode: "url", autocomplete: "url" },
  search: { inputMode: "search", autocomplete: "off" },
  password: { inputMode: "text", autocomplete: "current-password" },
};
const PLAIN_TEXT_HINT = { inputMode: "text", autocomplete: "off" };

// The hidden input back to just the placeholder, the caret after it, so the
// next edit is all that changes.
function resetKeyboard(kb: HTMLInputElement): void {
  kb.value = KEYBOARD_PLACEHOLDER;
  kb.setSelectionRange(
    KEYBOARD_PLACEHOLDER.length,
    KEYBOARD_PLACEHOLDER.length,
  );
}

function pressKey(
  send: Send,
  key: string,
  keyCode: number,
  { text, modifiers }: { text?: string; modifiers?: number } = {},
): void {
  const fields = {
    key,
    code: key,
    windowsVirtualKeyCode: keyCode,
    nativeVirtualKeyCode: keyCode,
    modifiers,
  };
  send({ type: "key", event: "keyDown", ...fields, text });
  send({ type: "key", event: "keyUp", ...fields });
}

/** Forward one edit of the hidden input: an erased character, typed or pasted text, or an autofill. */
function forwardEdit(send: Send, value: string, pasted: boolean): void {
  if (!value) {
    pressKey(send, "Backspace", 8);
  } else if (!value.startsWith(KEYBOARD_PLACEHOLDER)) {
    // Autofill overwrites the input, placeholder included.
    send({ type: "text", text: value, replace: true });
  } else if (value.length > KEYBOARD_PLACEHOLDER.length) {
    const text = value.slice(KEYBOARD_PLACEHOLDER.length);
    send(pasted ? { type: "text", text, paste: true } : { type: "text", text });
  }
}

/** Lay the hidden input over a field, so the phone scrolls that field clear of its keyboard. */
function takeShapeOf(
  kb: HTMLInputElement,
  field: BrowserTypingField,
  page: { w: number; h: number },
): void {
  const hint = TYPE_HINTS[field.type] ?? PLAIN_TEXT_HINT;
  // An email or number input refuses setSelectionRange, so inputMode picks those keyboards.
  kb.type = field.type === "password" ? "password" : "text";
  kb.inputMode = field.inputmode || hint.inputMode;
  kb.setAttribute("autocomplete", field.autocomplete || hint.autocomplete);
  kb.style.left = `${(field.x / page.w) * 100}%`;
  kb.style.top = `${(field.y / page.h) * 100}%`;
  kb.style.width = `${(field.width / page.w) * 100}%`;
  kb.style.height = `${(field.height / page.h) * 100}%`;
}

function fieldAt(
  fields: BrowserTypingField[],
  { x, y }: LivePoint,
): BrowserTypingField | undefined {
  // The last match: a field inside another is listed after it.
  return fields.findLast(
    (f) => x >= f.x && x <= f.x + f.width && y >= f.y && y <= f.y + f.height,
  );
}

/**
 * A phone's own keyboard on the live page. A phone opens it only for a real input
 * focused inside the tap itself, so the host says ahead of time where the page
 * takes typing, and a tap there focuses one hidden input laid over that field.
 * What it commits goes out as `text`, on every surface that shows the browser.
 */
export function useLiveKeyboard({
  keyboard,
  cssSizeRef,
  send,
  enabled,
}: {
  /** The hidden input, as an element: it mounts only once the stream is live,
   * after input is enabled, and its listeners must bind then. */
  keyboard: HTMLInputElement | null;
  cssSizeRef: RefObject<{ w: number; h: number }>;
  send: Send;
  enabled: boolean;
}) {
  const fieldsRef = useRef<BrowserTypingField[]>([]);

  useEffect(() => {
    const kb = keyboard;
    if (!enabled || !kb) return undefined;
    let composing = false;
    const read = (pasted = false) => {
      forwardEdit(send, kb.value, pasted);
      resetKeyboard(kb);
    };
    const onCompositionStart = () => {
      composing = true;
    };
    // A word being composed (autocorrect, swipe typing) is read once it lands.
    const onCompositionEnd = () => {
      composing = false;
      read();
    };
    const onInput = (e: Event) => {
      if (composing) return;
      read((e as InputEvent).inputType === "insertFromPaste");
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Enter") {
        e.preventDefault();
        pressKey(send, "Enter", 13, { text: "\r" });
      } else if (NAVIGATION_KEYS.has(e.key)) {
        e.preventDefault();
        pressKey(send, e.key, e.keyCode, { modifiers: toModifiers(e) });
      }
    };
    kb.addEventListener("compositionstart", onCompositionStart);
    kb.addEventListener("compositionend", onCompositionEnd);
    kb.addEventListener("input", onInput);
    kb.addEventListener("keydown", onKeyDown);
    return () => {
      kb.removeEventListener("compositionstart", onCompositionStart);
      kb.removeEventListener("compositionend", onCompositionEnd);
      kb.removeEventListener("input", onInput);
      kb.removeEventListener("keydown", onKeyDown);
    };
  }, [enabled, keyboard, send]);

  const setFields = useCallback((fields: BrowserTypingField[]) => {
    fieldsRef.current = fields;
  }, []);

  /** Open the keyboard for the field tapped, or put it away when none was. */
  const tapPage = useCallback(
    (point: LivePoint) => {
      if (!keyboard) return;
      // Blurred even when another field follows: a phone re-reads the keyboard kind only on focus.
      keyboard.blur();
      const field = fieldAt(fieldsRef.current, point);
      if (!field) return;
      takeShapeOf(keyboard, field, cssSizeRef.current);
      resetKeyboard(keyboard);
      keyboard.focus();
    },
    [keyboard, cssSizeRef],
  );

  /** Open the keyboard for whatever has focus on the page: a field the host cannot see. */
  const openKeyboard = useCallback(() => {
    if (!keyboard) return;
    resetKeyboard(keyboard);
    keyboard.focus();
  }, [keyboard]);

  return { setFields, tapPage, openKeyboard };
}
