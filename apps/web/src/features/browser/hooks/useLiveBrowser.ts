import { useCallback, useEffect, useRef, useState } from "react";
import type {
  BrowserControlsMessage,
  BrowserCursorMessage,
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
  TOUCH_SCREEN_QUERY,
} from "../constants";
import { openPicture } from "../live/wire";
import type { PageMessage } from "../live/wire.types";
import type { LiveCursor, LivePress } from "../types";
import { useLivePage } from "./useLivePage";

type LiveMessage =
  | PageMessage
  | BrowserCursorMessage
  | BrowserControlsMessage
  | BrowserQuestionMessage;

/** "lost": the link stopped answering and may again. "lapsed": it ran out while its step still
 * waits on the user. "closed": the session, or the step the link was for, is over. */
export type LiveStatus = "connecting" | "live" | "lost" | "lapsed" | "closed";

export type LiveBrowser = ReturnType<typeof useLiveBrowser>;

const NO_CONTROLS: BrowserControlsMessage["controls"] = [];
type PageTab = Omit<Extract<PageMessage, { type: "tab" }>, "type">;

const NO_TAB: PageTab = { url: null, title: null, favicon: null };

const RECONNECT_ATTEMPTS = 3;
// The first redial goes at once: most drops are a moment's, and a user mid-login is watching.
const RECONNECT_DELAY_MS = 1500;

/**
 * Shows GAIA's browser live and, when interactive, has the user use it (see LivePage).
 * A dropped socket asks `onDropped` for a fresh URL and is redialled a few times, then is
 * "lost" until `redial`; a session that ended is "closed". A new `socketUrl` always dials at once.
 */
export function useLiveBrowser(
  socketUrl: string | null,
  interactive: boolean,
  onDropped?: () => void,
) {
  const wsRef = useRef<WebSocket | null>(null);
  const [status, setStatus] = useState<LiveStatus>("connecting");
  // Which page it is — drives the panel's tab + URL bar.
  const [tab, setTab] = useState(NO_TAB);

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

  const send = useCallback((msg: BrowserLiveInputMessage) => {
    const ws = wsRef.current;
    if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
  }, []);

  const { page, stageRef, shown, loading, leaving, sizeFor } = useLivePage({
    send,
    driven: interactive && !!socketUrl,
  });

  const pick = useCallback(
    (id: number, choice: number | string) => send({ type: "pick", id, choice }),
    [send],
  );
  const paste = useCallback(
    (text: string) => send({ type: "text", text, paste: true }),
    [send],
  );
  const openKeyboard = useCallback(() => page?.openKeyboard(), [page]);
  const answer = useCallback(
    (number: number, accept: boolean, text?: string) => {
      // Gone at once; the next question, even an equal one, comes with its own number.
      setQuestion((open) => (open?.number === number ? null : open));
      send({ type: "answer", number, accept, text });
    },
    [send],
  );

  // Kept so a redialled socket learns the screen size too.
  const viewportRef = useRef<BrowserViewportMessage | null>(null);
  /** Show the page at this size, for as long as the user is the one driving it. */
  const fitTo = useCallback(
    (width: number, height: number) => {
      viewportRef.current = {
        type: "viewport",
        ...sizeFor(width, height),
        touch: window.matchMedia(TOUCH_SCREEN_QUERY).matches,
      };
      send(viewportRef.current);
    },
    [send, sizeFor],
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
    if (!url || !page) return undefined;

    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    setStatus("connecting");
    const ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";
    wsRef.current = ws;

    ws.onopen = () => {
      setStatus("live");
      // The host sends this connection the page from its start.
      page.reset();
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
      const { width, height } = page.size;
      const at = { x: msg.x / width, y: msg.y / height };
      setCursor(at);
      clearTimeout(cursorIdleTimer.current);
      cursorIdleTimer.current = setTimeout(
        () => setCursor(null),
        LIVE_CURSOR_IDLE_MS,
      );
      if (!msg.pressed) return;
      // Rings at GAIA's press until the ring has played.
      setPress({ ...at, clicks: msg.clicks });
      clearTimeout(pressTimer.current);
      pressTimer.current = setTimeout(() => setPress(null), LIVE_CLICK_RING_MS);
    };
    ws.onmessage = (ev: MessageEvent<string | ArrayBuffer>) => {
      if (typeof ev.data !== "string") {
        // Only a picture proves the link: a host that is down can still take a socket and drop it.
        attemptsLeftRef.current = RECONNECT_ATTEMPTS;
        page.take(openPicture(ev.data));
        return;
      }
      let msg: LiveMessage;
      try {
        msg = JSON.parse(ev.data) as LiveMessage;
      } catch {
        return;
      }
      switch (msg.type) {
        case "tab":
          setTab({ url: msg.url, title: msg.title, favicon: msg.favicon });
          break;
        case "leaving":
          leaving();
          break;
        case "cursor":
          onCursor(msg);
          break;
        case "question":
          setQuestion(msg.question);
          break;
        case "controls":
          page.placeControls(msg.y);
          setControls(msg.controls);
          break;
        default:
          page.take(msg);
      }
    };

    return () => {
      if (retryTimer) clearTimeout(retryTimer);
      ws.onopen = null;
      ws.onclose = null;
      ws.onmessage = null;
      ws.close();
      if (wsRef.current === ws) wsRef.current = null;
    };
  }, [dial, page, send, leaving]);

  return {
    stageRef,
    controlsLayer: page?.controls ?? null,
    openKeyboard,
    fitTo,
    redial,
    status,
    shown,
    loading,
    page: tab,
    cursor,
    press,
    question,
    answer,
    controls,
    pick,
    paste,
  };
}
