// CDP modifier bitmask: without it, Shift-selection and Ctrl combos silently no-op.
const ALT = 1;
const CTRL = 2;
const META = 4;
const SHIFT = 8;

// The text a non-printable key must carry for CDP to perform its action.
const KEY_ACTION_TEXT: Record<string, string | undefined> = { Enter: "\r" };

const V_KEY_CODE = 86;

interface PageKey {
  key: string;
  code: string;
  keyCode: number;
  modifiers: number;
  /** What the key types; undefined for one that types nothing. */
  text?: string;
}

// GAIA's browser is Chrome on Linux: what a Mac does with Cmd and an arrow, it does with these.
const MAC_CMD_ARROWS: Record<
  string,
  { key: string; keyCode: number; ctrl: boolean } | undefined
> = {
  ArrowLeft: { key: "Home", keyCode: 36, ctrl: false },
  ArrowRight: { key: "End", keyCode: 35, ctrl: false },
  ArrowUp: { key: "Home", keyCode: 36, ctrl: true },
  ArrowDown: { key: "End", keyCode: 35, ctrl: true },
};
// Option with these moves or erases by a word there, which is Ctrl's job here.
const WORD_KEYS = new Set(["ArrowLeft", "ArrowRight", "Backspace", "Delete"]);

function isMac(): boolean {
  return navigator.platform.includes("Mac");
}

export function toModifiers(
  e: Pick<MouseEvent, "altKey" | "ctrlKey" | "metaKey" | "shiftKey">,
): number {
  const meta = isMac() ? CTRL : META;
  return (
    (e.altKey ? ALT : 0) |
    (e.ctrlKey ? CTRL : 0) |
    (e.metaKey ? meta : 0) |
    (e.shiftKey ? SHIFT : 0)
  );
}

// What a key an input method has taken reads as, in every browser.
const COMPOSING_KEY_CODE = 229;

/** Whether an input method has taken the key, and will give the text it makes of it whole. */
export function isComposed(e: KeyboardEvent): boolean {
  return e.isComposing || e.keyCode === COMPOSING_KEY_CODE;
}

/** Whether the key asks the user's own browser to paste, which it must then be left to do. */
export function asksToPaste(e: KeyboardEvent): boolean {
  if (e.key === "Insert") return e.shiftKey;
  return e.keyCode === V_KEY_CODE && (isMac() ? e.metaKey : e.ctrlKey);
}

/** The key GAIA's browser must be given for this one to do there what it does on the user's keyboard. */
export function toPageKey(e: KeyboardEvent): PageKey {
  const pressed = { key: e.key, code: e.code, keyCode: e.keyCode };
  const modifiers = toModifiers(e);
  // AltGr reads as Ctrl+Alt on Windows, and Option as Alt on a Mac: both there only to type a character.
  const typesWithAlt =
    e.key.length === 1 &&
    (e.getModifierState("AltGraph") || (isMac() && e.altKey && !e.ctrlKey));
  if (typesWithAlt && !e.metaKey) {
    return { ...pressed, modifiers: modifiers & SHIFT, text: e.key };
  }
  if (isMac()) {
    if (e.key === "Meta") {
      return { key: "Control", code: "ControlLeft", keyCode: 17, modifiers };
    }
    const jump = e.metaKey ? MAC_CMD_ARROWS[e.key] : undefined;
    if (jump) {
      const held = (modifiers & SHIFT) | (jump.ctrl ? CTRL : 0);
      return {
        key: jump.key,
        code: jump.key,
        keyCode: jump.keyCode,
        modifiers: held,
      };
    }
    if (e.altKey && WORD_KEYS.has(e.key)) {
      return { ...pressed, modifiers: (modifiers & SHIFT) | CTRL };
    }
  }
  const chord = e.ctrlKey || e.metaKey;
  const text = e.key.length === 1 && !chord ? e.key : KEY_ACTION_TEXT[e.key];
  return { ...pressed, modifiers, text };
}
