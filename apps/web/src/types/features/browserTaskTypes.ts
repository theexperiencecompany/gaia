/**
 * Browser-automation card payloads streamed as `browser_task_data` tool_data, and
 * the live-view wire protocol. The card shapes live in the shared lib, where the
 * bot follower renders them too.
 */

export type { HandoffDecision as BrowserHandoffDecision } from "@shared/api/generated";
export type {
  BrowserHandoffSnapshot,
  BrowserTaskSnapshot,
} from "@shared/conversation/browser-cards.types";

/**
 * Live-view WebSocket wire protocol. The API proxies these between the viewer
 * and the browser host: the host streams `frame`s out and says what the page takes and asks;
 * the viewer sends what the user does back (only when interactive).
 */

export interface BrowserFrameMessage {
  /** The icon the page itself declares — what the user's own browser tab shows. */
  favicon?: string | null;
  type: "frame";
  /** Counts the frames sent to this viewer; absent from a host that does not pace them. */
  seq?: number;
  data: string; // base64-encoded JPEG
  url?: string | null;
  title?: string | null;
  /** Page CSS size the frame was captured at — the coordinate space CDP input
   * expects. The frame bitmap may be downscaled relative to this. */
  cssWidth?: number | null;
  cssHeight?: number | null;
}

/** A place on the page that takes typing: its box in page CSS pixels, and the page's own
 * hints for which keyboard and autofill suit it. Never what it holds. */
export interface BrowserTypingField {
  x: number;
  y: number;
  width: number;
  height: number;
  type: string;
  inputmode: string;
  autocomplete: string;
}

/** Every such place on screen, sent to a viewer that sent its `viewport`. */
export interface BrowserFieldsMessage {
  type: "fields";
  fields: BrowserTypingField[];
}

/** A control Chrome draws outside the page, so the stream never shows it: its box in page CSS
 * pixels, what it holds, and a dropdown's lines. */
export interface BrowserNativeControl {
  id: number;
  kind:
    | "select"
    | "date"
    | "time"
    | "month"
    | "week"
    | "datetime-local"
    | "color";
  x: number;
  y: number;
  width: number;
  height: number;
  label: string;
  value: string;
  /** The dropdown's chosen line; -1 when none is, and for every other kind. */
  selected: number;
  min: string;
  max: string;
  step: string;
  options: {
    label: string;
    group: string;
    disabled: boolean;
    hidden: boolean;
  }[];
}

/** Every such control on screen, for as long as the user holds the browser. */
export interface BrowserControlsMessage {
  type: "controls";
  controls: BrowserNativeControl[];
}

/** What a page asks and waits on: its alert, confirm, prompt, or leaving with unsaved changes. */
export interface BrowserPageQuestion {
  /** Names it in the answer, so a late one never lands on the next question. */
  number: number;
  kind: "alert" | "confirm" | "prompt" | "beforeunload";
  message: string;
  /** What a prompt's field starts with. */
  answer: string;
  site: string | null;
}

/** The question to show the user, or null once the page waits on none. */
export interface BrowserQuestionMessage {
  type: "question";
  question: BrowserPageQuestion | null;
}

/** Where the agent's pointer is, in the same page CSS pixels as the frame; `clicks`
 * grows by one with each press, and `pressed` marks an update that carries a press
 * this viewer has not seen, so a viewer joining late never pulses an old click. */
export interface BrowserCursorMessage {
  type: "cursor";
  x: number;
  y: number;
  clicks: number;
  pressed: boolean;
}

/** The CSS cursor keyword for what the viewer's own mouse is over: a hand on a link, a bar on text. */
export interface BrowserPointerMessage {
  type: "pointer";
  shape: string;
}

export type BrowserMouseEvent =
  | "mouseMoved"
  | "mousePressed"
  | "mouseReleased"
  | "mouseWheel";

export interface BrowserMouseMessage {
  type: "mouse";
  event: BrowserMouseEvent;
  x: number;
  y: number;
  button?: "left" | "middle" | "right";
  buttons?: number;
  clickCount?: number;
  deltaX?: number;
  deltaY?: number;
  /** CDP modifier bitmask: Alt=1, Ctrl=2, Meta=4, Shift=8. */
  modifiers?: number;
}

export interface BrowserKeyMessage {
  type: "key";
  event: "keyDown" | "keyUp";
  key: string;
  code: string;
  text?: string;
  windowsVirtualKeyCode?: number;
  nativeVirtualKeyCode?: number;
  /** CDP modifier bitmask: Alt=1, Ctrl=2, Meta=4, Shift=8. */
  modifiers?: number;
}

/** A phone keyboard's committed text, inserted into the page as one edit. */
export interface BrowserTextMessage {
  type: "text";
  text: string;
  /** The text is all the field should hold (an autofill), not an addition to it. */
  replace?: boolean;
  /** The user pasted it: the page is offered it as a paste before it is typed. */
  paste?: boolean;
}

/** What the user picked in a native control: a dropdown's line, or the value of another. */
export interface BrowserPickMessage {
  type: "pick";
  id: number;
  choice: number | string;
}

/** The user's answer to a page's question. */
export interface BrowserAnswerMessage {
  type: "answer";
  number: number;
  accept: boolean;
  text?: string;
}

/** The area a phone or tablet shows the page in: the page takes this size while the user drives. */
export interface BrowserViewportMessage {
  type: "viewport";
  width: number;
  height: number;
  /** The screen's device pixels per CSS pixel: a page at rest is shown this sharp. */
  scale: number;
}

/** The last frame this viewer drew: the host sends the next ones only as fast as they are drawn. */
export interface BrowserDrawnMessage {
  type: "drawn";
  seq: number;
}

export type BrowserLiveInputMessage =
  | BrowserDrawnMessage
  | BrowserMouseMessage
  | BrowserKeyMessage
  | BrowserTextMessage
  | BrowserPickMessage
  | BrowserAnswerMessage
  | BrowserViewportMessage;
