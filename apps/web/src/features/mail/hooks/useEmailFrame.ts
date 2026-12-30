import { useEffect, useEffectEvent, useRef } from "react";
import { useTheme } from "@/lib/theme/theme";

/** The page in the frame. While one loads, and once the frame is gone, there is none to touch. */
function pageIn(frame: HTMLIFrameElement | null): Document | undefined {
  const page = frame?.contentDocument;
  // Between two pages the document is there and empty, whatever its type says.
  const root: HTMLElement | null | undefined = page?.documentElement;
  return page && root && page.body ? page : undefined;
}

/** Give the page the text style of the place it is framed in; the mail's own styles still win. */
function applyTone(frame: HTMLIFrameElement, page: Document): void {
  const { color, colorScheme, font } = getComputedStyle(frame);
  Object.assign(page.documentElement.style, { color, colorScheme, font });
}

/** Make the frame as tall as its page, plus the sideways scrollbar when the page has one. */
function fitHeight(frame: HTMLIFrameElement, page: Document): void {
  const holder = frame.parentElement;
  const root = page.documentElement;
  // Measured from zero, or a page sized to its window would grow with every measure.
  // The parent holds its height meanwhile, so the scroll position does not jump.
  if (holder) holder.style.minHeight = `${holder.offsetHeight}px`;
  frame.style.height = "0";
  root.style.overflowY = "hidden";
  const height = root.scrollHeight;
  frame.style.height = `${height}px`;
  frame.style.height = `${2 * height - root.clientHeight}px`;
  // A block sized to the window grew with the frame, so what follows it needs a scroll.
  if (root.scrollHeight > root.clientHeight) root.style.overflowY = "auto";
  if (holder) holder.style.minHeight = "";
}

/** Load a page into a script-free frame, keep it sized and toned to its place, and hand over its links. */
export function useEmailFrame(page: string, onLink: (url: string) => void) {
  const frameRef = useRef<HTMLIFrameElement>(null);
  const theme = useTheme();

  const handleClick = useEffectEvent((event: MouseEvent) => {
    const link = (event.target as Element).closest("a[href], area[href]");
    const url = link?.getAttribute("href");
    if (!url) return;
    event.preventDefault();
    if (url.startsWith("#")) return;
    // The page has no address of its own to lend a link its protocol.
    onLink(url.startsWith("//") ? `https:${url}` : url);
  });

  // Set here, not as a prop: DOMPurify needs a browser, so the server must not send the page.
  useEffect(() => {
    const frame = frameRef.current;
    if (!frame) return;
    const observer = new ResizeObserver(() => {
      const shown = pageIn(frame);
      if (shown) fitHeight(frame, shown);
    });
    let loaded: Document | undefined;
    const handleLoad = () => {
      loaded = pageIn(frame);
      if (!loaded) return;
      applyTone(frame, loaded);
      loaded.addEventListener("click", handleClick);
      observer.observe(loaded.body);
    };
    frame.addEventListener("load", handleLoad);
    frame.srcdoc = page;
    return () => {
      frame.removeEventListener("load", handleLoad);
      observer.disconnect();
      loaded?.removeEventListener("click", handleClick);
    };
  }, [page]);

  useEffect(() => {
    const frame = frameRef.current;
    const shown = pageIn(frame);
    if (theme && frame && shown) applyTone(frame, shown);
  }, [theme]);

  return frameRef;
}
