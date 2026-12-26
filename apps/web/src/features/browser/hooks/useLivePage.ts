import { useCallback, useEffect, useRef, useState } from "react";
import type { BrowserLiveInputMessage } from "@/types/features/browserTaskTypes";
import {
  LIVE_FIT_MAX_PX,
  LIVE_LOADING_GIVES_UP_MS,
  LIVE_PRESS_LEAVES_MS,
  TOUCH_SCREEN_QUERY,
} from "../constants";
import { LivePage } from "../live/LivePage";

/** The page's size in CSS pixels, and the most it may be scaled up to fill its place. */
interface Fit {
  width: number;
  height: number;
  most: number;
}

/**
 * The live page as an element of its own, kept while React draws around it: `stageRef` is
 * where it is shown, scaled to that place's width. A surface may move it (inline to full
 * screen) and the same page goes along.
 */
export function useLivePage({
  send,
  driven,
}: {
  send: (message: BrowserLiveInputMessage) => void;
  /** What the user does reaches the page. */
  driven: boolean;
}) {
  const [page, setPage] = useState<LivePage | null>(null);
  const [stage, stageRef] = useState<HTMLElement | null>(null);
  // Whether there is a picture to look at yet.
  const [shown, setShown] = useState(false);
  const [loading, setLoading] = useState(false);
  const fit = useRef<Fit>({ width: 0, height: 0, most: 1 });
  const givesUp = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  /** Show that the next page is on its way, for this long at most. */
  const loadFor = useCallback((ms: number) => {
    clearTimeout(givesUp.current);
    setLoading(true);
    givesUp.current = setTimeout(() => setLoading(false), ms);
  }, []);
  const loaded = useCallback(() => {
    clearTimeout(givesUp.current);
    setLoading(false);
  }, []);
  const leaving = useCallback(
    () => loadFor(LIVE_LOADING_GIVES_UP_MS),
    [loadFor],
  );

  const lay = useCallback(() => {
    const { width, height, most } = fit.current;
    if (!page || !stage?.parentElement || !width) return;
    const scale = Math.min(most, stage.parentElement.clientWidth / width);
    page.root.style.transform = `scale(${scale})`;
    stage.style.width = `${width * scale}px`;
    stage.style.height = `${height * scale}px`;
  }, [page, stage]);
  const layRef = useRef(lay);
  useEffect(() => {
    layRef.current = lay;
  }, [lay]);

  useEffect(() => {
    const live = new LivePage({
      touch: window.matchMedia(TOUCH_SCREEN_QUERY).matches,
      send,
      onSize: (width, height) => {
        Object.assign(fit.current, { width, height });
        layRef.current();
        setShown(true);
      },
      onOpening: () => loadFor(LIVE_PRESS_LEAVES_MS),
      onOpened: loaded,
    });
    setPage(live);
    return () => {
      clearTimeout(givesUp.current);
      live.destroy();
      setPage(null);
      setShown(false);
    };
  }, [send, loadFor, loaded]);

  useEffect(() => page?.setDriven(driven), [page, driven]);

  useEffect(() => {
    const around = stage?.parentElement;
    if (!page || !stage || !around) return undefined;
    stage.prepend(page.root);
    lay();
    const observer = new ResizeObserver(lay);
    observer.observe(around);
    return () => observer.disconnect();
  }, [page, stage, lay]);

  /** The size to ask the host for so the page fills a place this large, and how sharp. */
  const sizeFor = useCallback((width: number, height: number) => {
    const most = Math.max(1, width / LIVE_FIT_MAX_PX, height / LIVE_FIT_MAX_PX);
    fit.current.most = most;
    return {
      width: Math.round(width / most),
      height: Math.round(height / most),
      scale: window.devicePixelRatio * most,
    };
  }, []);

  return { page, stageRef, shown, loading, leaving, sizeFor };
}
