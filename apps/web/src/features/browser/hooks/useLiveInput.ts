import { type RefObject, useEffect } from "react";
import type {
  BrowserLiveInputMessage,
  BrowserMouseMessage,
} from "@/types/features/browserTaskTypes";
import { touchGlide } from "./touchGlide";

const CDP_MOUSE_BUTTONS = ["left", "middle", "right"] as const;

// The text a non-printable key must carry for CDP to perform its action.
const KEY_ACTION_TEXT: Record<string, string | undefined> = { Enter: "\r" };

type Send = (msg: BrowserLiveInputMessage) => void;

/** A point on the page, in its CSS pixels. */
export interface LivePoint {
  x: number;
  y: number;
}

type CssSize = RefObject<{ w: number; h: number }>;

// CDP modifier bitmask (Alt=1, Ctrl=2, Meta=4, Shift=8): without it,
// Shift-selection, capital shortcuts and Cmd/Ctrl combos silently no-op.
export function toModifiers(e: MouseEvent | KeyboardEvent): number {
  return (
    (e.altKey ? 1 : 0) |
    (e.ctrlKey ? 2 : 0) |
    (e.metaKey ? 4 : 0) |
    (e.shiftKey ? 8 : 0)
  );
}

/**
 * Forwards the user's input on the live canvas as CDP-shaped messages, for
 * every surface that shows it (chat card, side panel, full-page live view).
 *
 * Pointer and keys map one to one. On a touch screen a tap is one click, told to
 * `onTap` first so the keyboard can open inside the gesture (useLiveKeyboard), and
 * a drag scrolls the page as a wheel at the point it started, gliding on after a flick.
 */
export function useLiveInput({
  canvasRef,
  cssSizeRef,
  send,
  onTap,
  enabled,
}: {
  canvasRef: RefObject<HTMLCanvasElement | null>;
  cssSizeRef: CssSize;
  send: Send;
  /** A finger tapped the page here, in page CSS pixels. */
  onTap: (point: LivePoint) => void;
  enabled: boolean;
}) {
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!enabled || !canvas) return undefined;

    const scale = () => {
      const rect = canvas.getBoundingClientRect();
      const { w, h } = cssSizeRef.current;
      return { rect, sx: w / rect.width, sy: h / rect.height };
    };
    const toPoint = (e: { clientX: number; clientY: number }) => {
      const { rect, sx, sy } = scale();
      return {
        x: Math.round((e.clientX - rect.left) * sx),
        y: Math.round((e.clientY - rect.top) * sy),
      };
    };

    // Coalesce moves and drags to one message per animation frame: a raw
    // stream queues behind the WebSocket + CDP hop and delays the events that
    // matter (press, release).
    let pendingMove: BrowserMouseMessage | null = null;
    let pendingWheel: BrowserMouseMessage | null = null;
    let raf = 0;
    const flush = () => {
      raf = 0;
      if (pendingMove) send(pendingMove);
      if (pendingWheel) send(pendingWheel);
      pendingMove = null;
      pendingWheel = null;
    };
    const schedule = () => {
      if (!raf) raf = requestAnimationFrame(flush);
    };

    const onMove = (e: MouseEvent) => {
      pendingMove = {
        type: "mouse",
        event: "mouseMoved",
        ...toPoint(e),
        buttons: e.buttons,
        modifiers: toModifiers(e),
      };
      schedule();
    };
    const onButton =
      (event: "mousePressed" | "mouseReleased") => (e: MouseEvent) => {
        e.preventDefault();
        if (event === "mousePressed") canvas.focus();
        flush();
        send({
          type: "mouse",
          event,
          ...toPoint(e),
          button: CDP_MOUSE_BUTTONS[e.button] ?? "left",
          buttons: e.buttons,
          clickCount: e.detail || 1,
          modifiers: toModifiers(e),
        });
      };
    const onDown = onButton("mousePressed");
    const onUp = onButton("mouseReleased");
    const onContext = (e: MouseEvent) => e.preventDefault();
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      send({
        type: "mouse",
        event: "mouseWheel",
        ...toPoint(e),
        deltaX: e.deltaX,
        deltaY: e.deltaY,
        modifiers: toModifiers(e),
      });
    };
    const onKey = (event: "keyDown" | "keyUp") => (e: KeyboardEvent) => {
      e.preventDefault();
      // CDP fires a key's default action only when `text` is set: a printable
      // char sends itself, Enter must send "\r", other keys act on their
      // virtual key code, and a Ctrl/Meta chord is not text.
      const printable = e.key.length === 1 && !e.ctrlKey && !e.metaKey;
      const text = printable ? e.key : KEY_ACTION_TEXT[e.key];
      send({
        type: "key",
        event,
        key: e.key,
        code: e.code,
        text: event === "keyDown" ? text : undefined,
        windowsVirtualKeyCode: e.keyCode,
        nativeVirtualKeyCode: e.keyCode,
        modifiers: toModifiers(e),
      });
    };
    const onKeyDown = onKey("keyDown");
    const onKeyUp = onKey("keyUp");

    let touch: {
      start: { x: number; y: number };
      x: number;
      y: number;
      moved: boolean;
    } | null = null;
    let scrolledAt = { x: 0, y: 0 };
    const scrollBy = ({ dx, dy }: { dx: number; dy: number }) => {
      const { sx, sy } = scale();
      const wheel = pendingWheel ?? {
        type: "mouse",
        event: "mouseWheel",
        ...scrolledAt,
        deltaX: 0,
        deltaY: 0,
      };
      wheel.deltaX = (wheel.deltaX ?? 0) + dx * sx;
      wheel.deltaY = (wheel.deltaY ?? 0) + dy * sy;
      pendingWheel = wheel;
    };
    const glide = touchGlide((step) => {
      scrollBy(step);
      flush();
    });
    const onTouchStart = (e: TouchEvent) => {
      const caught = glide.stop();
      const t = e.touches.length === 1 ? e.touches[0] : null;
      touch = t
        ? // A finger that catches a glide only stops it: it is not a tap.
          { start: toPoint(t), x: t.clientX, y: t.clientY, moved: caught }
        : null;
    };
    const onTouchMove = (e: TouchEvent) => {
      if (!touch || e.touches.length !== 1) return;
      e.preventDefault();
      const t = e.touches[0];
      const step = { dx: touch.x - t.clientX, dy: touch.y - t.clientY };
      scrolledAt = touch.start;
      scrollBy(step);
      glide.moved(step);
      touch = { ...touch, x: t.clientX, y: t.clientY, moved: true };
      schedule();
    };
    const onTouchEnd = (e: TouchEvent) => {
      if (!touch) return;
      // Cancelled either way: a drag is not a click, and a tap is sent here, since the
      // emulated mouse events would take focus back from the keyboard.
      e.preventDefault();
      const { start, moved } = touch;
      touch = null;
      if (moved) {
        glide.release();
        return;
      }
      onTap(start);
      const press = {
        type: "mouse",
        ...start,
        button: "left",
        clickCount: 1,
      } as const;
      send({ ...press, event: "mousePressed", buttons: 1 });
      send({ ...press, event: "mouseReleased", buttons: 0 });
    };

    const listeners: [string, EventListener, AddEventListenerOptions?][] = [
      ["mousemove", onMove as EventListener],
      ["mousedown", onDown as EventListener],
      ["mouseup", onUp as EventListener],
      ["contextmenu", onContext as EventListener],
      ["wheel", onWheel as EventListener, { passive: false }],
      ["keydown", onKeyDown as EventListener],
      ["keyup", onKeyUp as EventListener],
      ["touchstart", onTouchStart as EventListener, { passive: true }],
      ["touchmove", onTouchMove as EventListener, { passive: false }],
      ["touchend", onTouchEnd as EventListener, { passive: false }],
    ];
    for (const [type, fn, opts] of listeners)
      canvas.addEventListener(type, fn, opts);
    return () => {
      if (raf) cancelAnimationFrame(raf);
      glide.stop();
      for (const [type, fn] of listeners) canvas.removeEventListener(type, fn);
    };
  }, [enabled, canvasRef, cssSizeRef, send, onTap]);
}
