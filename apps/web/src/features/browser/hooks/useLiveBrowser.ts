import { useCallback, useEffect, useRef, useState } from "react";
import type {
  BrowserControlsMessage,
  BrowserCursorMessage,
  BrowserFieldsMessage,
  BrowserFrameMessage,
  BrowserLiveInputMessage,
  BrowserPageQuestion,
  BrowserQuestionMessage,
  BrowserViewportMessage,
} from "@/types/features/browserTaskTypes";
import {
  LIVE_CLICK_RING_MS,
  LIVE_CURSOR_IDLE_MS,
  LIVE_VIEW_LINK_LAPSED_CLOSE_CODE,
  LIVE_VIEW_SESSION_GONE_CLOSE_CODE,
} from "../constants";
import type { LiveControls, LiveCursor, LivePress } from "../types";
import { type LivePoint, useLiveInput } from "./useLiveInput";
import { useLiveKeyboard } from "./useLiveKeyboard";

type LiveMessage =
  | BrowserFrameMessage
  | BrowserCursorMessage
  | BrowserFieldsMessage
  | BrowserControlsMessage
  | BrowserQuestionMessage;

/** "lost": the link stopped answering and may again. "lapsed": it ran out while its step still
 * waits on the user. "closed": the session, or the step the link was for, is over. */
export type LiveStatus = "connecting" | "live" | "lost" | "lapsed" | "closed";

export type LiveBrowser = ReturnType<typeof useLiveBrowser>;

const NO_CONTROLS: LiveControls = { controls: [], width: 1, height: 1 };

const RECONNECT_ATTEMPTS = 3;
// The first redial goes at once: most drops are a moment's, and a user mid-login is watching.
const RECONNECT_DELAY_MS = 1500;

/**
 * Streams live-view JPEG frames onto a canvas and, when interactive, forwards
 * the user's input (see useLiveInput). A dropped socket asks `onDropped` for a
 * fresh URL and is redialled a few times, then is "lost" until `redial`; a session
 * that ended is "closed". A new `socketUrl` always dials at once.
 */
export function useLiveBrowser(
  socketUrl: string | null,
  interactive: boolean,
  onDropped?: () => void,
) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  // The editable element over the canvas, which holds focus and takes the keys.
  const [typing, setTyping] = useState<HTMLElement | null>(null);
  // State, not a ref: the keyboard input mounts later than the canvas, and
  // useLiveKeyboard binds to it when it does.
  const [keyboard, setKeyboard] = useState<HTMLInputElement | null>(null);
  const wsRef = useRef<WebSocket | null>(null);
  // Page CSS size — the coordinate space CDP input expects. The frame bitmap can
  // be a downscaled rendering of it, so pointer math must use THIS, never the
  // bitmap size, or clicks land short of the target.
  const cssSizeRef = useRef<{ w: number; h: number }>({ w: 1280, h: 800 });
  const [status, setStatus] = useState<LiveStatus>("connecting");
  // Whether there is a picture to look at yet.
  const [shown, setShown] = useState(false);
  // Latest page identity off the frame stream — drives the panel's tab + URL bar.
  const [page, setPage] = useState<{
    url: string | null;
    title: string | null;
    favicon: string | null;
  }>({ url: null, title: null, favicon: null });

  // What the page waits on the user for, and what they press outside it.
  const [question, setQuestion] = useState<BrowserPageQuestion | null>(null);
  const [controls, setControls] = useState(NO_CONTROLS);

  // Where GAIA's pointer is, as fractions of the page so it holds at any size.
  const [cursor, setCursor] = useState<LiveCursor | null>(null);
  const [press, setPress] = useState<LivePress | null>(null);
  // Lives here, not in the overlay, which unmounts while the user has control and
  // would otherwise count its remount as fresh pointing.
  const cursorIdleTimer = useRef<ReturnType<typeof setTimeout> | undefined>(
    undefined,
  );
  // The press lives here for the length of its ring, not in the overlay, which a surface
  // change remounts: a press retained there would pulse again.
  const pressTimer = useRef<ReturnType<typeof setTimeout> | undefined>(
    undefined,
  );
  useEffect(
    () => () => {
      clearTimeout(cursorIdleTimer.current);
      clearTimeout(pressTimer.current);
    },
    [],
  );

  /** Ring at a press, wherever it came from, until the ring has played. */
  const ring = useCallback((next: LivePress) => {
    setPress(next);
    clearTimeout(pressTimer.current);
    pressTimer.current = setTimeout(() => setPress(null), LIVE_CLICK_RING_MS);
  }, []);

  const send = useCallback((msg: BrowserLiveInputMessage) => {
    const ws = wsRef.current;
    if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
  }, []);

  const pick = useCallback(
    (id: number, choice: number | string) => send({ type: "pick", id, choice }),
    [send],
  );
  const paste = useCallback(
    (text: string) => send({ type: "text", text, paste: true }),
    [send],
  );
  const answer = useCallback(
    (number: number, accept: boolean, text?: string) => {
      // Gone at once; the next question, even an equal one, comes with its own number.
      setQuestion((open) => (open?.number === number ? null : open));
      send({ type: "answer", number, accept, text });
    },
    [send],
  );

  const enabled = interactive && !!socketUrl;
  const { setFields, tapPage, openKeyboard } = useLiveKeyboard({
    keyboard,
    cssSizeRef,
    send,
    enabled,
  });

  const presses = useRef(0);
  const onTap = useCallback(
    (point: LivePoint) => {
      tapPage(point);
      // The page's own answer takes a round trip; the finger is answered here, at once.
      const { w, h } = cssSizeRef.current;
      presses.current += 1;
      ring({ x: point.x / w, y: point.y / h, clicks: presses.current });
    },
    [tapPage, ring],
  );

  // Kept so a redialled socket learns the screen size too.
  const viewportRef = useRef<BrowserViewportMessage | null>(null);
  /** Show the page at this size, for as long as the user is the one driving it. */
  const fitTo = useCallback(
    (width: number, height: number) => {
      viewportRef.current = {
        type: "viewport",
        width,
        height,
        scale: window.devicePixelRatio,
      };
      send(viewportRef.current);
    },
    [send],
  );

  // Read through a ref so a parent passing a new closure never redials.
  const onDroppedRef = useRef(onDropped);
  useEffect(() => {
    onDroppedRef.current = onDropped;
  }, [onDropped]);

  const attemptsLeftRef = useRef(RECONNECT_ATTEMPTS);
  // One dial per value: a new URL dials at once, a retry of the same URL is a
  // new attempt object, so either way the effect below runs again.
  const [dial, setDial] = useState({ url: socketUrl, attempt: 0 });
  if (dial.url !== socketUrl) setDial({ url: socketUrl, attempt: 0 });

  const redial = useCallback(() => {
    attemptsLeftRef.current = RECONNECT_ATTEMPTS;
    setDial((d) => ({ url: d.url, attempt: d.attempt + 1 }));
  }, []);

  useEffect(() => {
    const url = dial.url;
    if (!url) return undefined;

    // The canvas is looked up per frame: a surface may move it (inline to a
    // full-screen modal) while the socket stays up.
    const img = new window.Image();
    let showing: number | undefined;
    // A picture that would not decode counts too: the host holds the next one until it hears.
    const tellDrawn = () => {
      if (showing !== undefined) send({ type: "drawn", seq: showing });
    };
    img.onerror = tellDrawn;
    img.onload = () => {
      tellDrawn();
      const canvas = canvasRef.current;
      const ctx = canvas?.getContext("2d");
      const w = img.naturalWidth;
      const h = img.naturalHeight;
      if (!canvas || !ctx || !w || !h) return;
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
      }
      ctx.drawImage(img, 0, 0, w, h);
      setShown(true);
    };

    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    setStatus("connecting");
    const ws = new WebSocket(url);
    wsRef.current = ws;

    ws.onopen = () => {
      attemptsLeftRef.current = RECONNECT_ATTEMPTS;
      setStatus("live");
      // Nothing drawn yet: from here the host sends only what this link keeps up with.
      send({ type: "drawn", seq: 0 });
      if (viewportRef.current) send(viewportRef.current);
    };
    ws.onclose = (event: CloseEvent) => {
      // Said again, if still so, by the next connection.
      setQuestion(null);
      setControls(NO_CONTROLS);
      if (event.code === LIVE_VIEW_LINK_LAPSED_CLOSE_CODE) {
        setStatus("lapsed");
        return;
      }
      // The session ended: there is nothing left to watch or to mint a link for.
      if (event.code === LIVE_VIEW_SESSION_GONE_CLOSE_CODE) {
        setStatus("closed");
        return;
      }
      if (attemptsLeftRef.current <= 0) {
        setStatus("lost");
        return;
      }
      setStatus("connecting");
      const firstTry = attemptsLeftRef.current === RECONNECT_ATTEMPTS;
      attemptsLeftRef.current -= 1;
      // A renewed token arrives as a new URL and dials at once; the timer
      // redials this URL when nothing newer comes.
      onDroppedRef.current?.();
      retryTimer = setTimeout(
        () =>
          setDial((d) => (d.url === url ? { url, attempt: d.attempt + 1 } : d)),
        firstTry ? 0 : RECONNECT_DELAY_MS,
      );
    };
    const onCursor = (msg: BrowserCursorMessage) => {
      const { w, h } = cssSizeRef.current;
      setCursor({ x: msg.x / w, y: msg.y / h });
      clearTimeout(cursorIdleTimer.current);
      cursorIdleTimer.current = setTimeout(
        () => setCursor(null),
        LIVE_CURSOR_IDLE_MS,
      );
      if (msg.pressed) {
        ring({ x: msg.x / w, y: msg.y / h, clicks: msg.clicks });
      }
    };
    const onFrame = (msg: BrowserFrameMessage) => {
      if (msg.cssWidth && msg.cssHeight) {
        cssSizeRef.current = { w: msg.cssWidth, h: msg.cssHeight };
      }
      setPage((prev) =>
        prev.url === (msg.url ?? null) &&
        prev.title === (msg.title ?? null) &&
        prev.favicon === (msg.favicon ?? null)
          ? prev
          : {
              url: msg.url ?? null,
              title: msg.title ?? null,
              favicon: msg.favicon ?? null,
            },
      );
      showing = msg.seq;
      img.src = `data:image/jpeg;base64,${msg.data}`;
    };
    ws.onmessage = (ev: MessageEvent<string>) => {
      let msg: LiveMessage;
      try {
        msg = JSON.parse(ev.data) as LiveMessage;
      } catch {
        return;
      }
      switch (msg.type) {
        case "frame":
          onFrame(msg);
          break;
        case "cursor":
          onCursor(msg);
          break;
        case "fields":
          setFields(msg.fields);
          break;
        case "question":
          setQuestion(msg.question);
          break;
        case "controls":
          setControls({
            controls: msg.controls,
            width: cssSizeRef.current.w,
            height: cssSizeRef.current.h,
          });
          break;
      }
    };

    return () => {
      if (retryTimer) clearTimeout(retryTimer);
      // A frame decode in flight would otherwise draw onto a detached canvas
      // after unmount; drop the handler and abort the load.
      img.onload = null;
      img.onerror = null;
      img.src = "";
      ws.onopen = null;
      ws.onclose = null;
      ws.onmessage = null;
      ws.close();
      if (wsRef.current === ws) wsRef.current = null;
    };
  }, [dial, send, setFields, ring]);

  useEffect(() => {
    // A page often focuses a field by itself, which then looks ready to be typed into without a click.
    // Taken only from nothing: a user typing elsewhere, the chat's composer say, stays there.
    if (enabled && shown && document.activeElement === document.body)
      typing?.focus({ preventScroll: true });
  }, [enabled, shown, typing]);

  useLiveInput({ canvasRef, typing, cssSizeRef, send, onTap, enabled });

  return {
    canvasRef,
    typingRef: setTyping,
    keyboardRef: setKeyboard,
    openKeyboard,
    fitTo,
    redial,
    status,
    shown,
    page,
    cursor,
    press,
    question,
    answer,
    controls,
    pick,
    paste,
  };
}
