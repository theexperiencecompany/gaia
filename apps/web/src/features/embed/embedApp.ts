import {
  EMBED_DATA_EVENT,
  EMBED_DATA_KEY,
  EMBED_REPLY_EVENT,
} from "@shared/embed/protocol";
import type {
  EmbedCall,
  EmbedMessage,
  EmbedReply,
  EmbedView,
  EmbedViews,
} from "@shared/embed/protocol.types";
import { useCallback, useSyncExternalStore } from "react";

declare global {
  interface Window {
    /** Set by the phone app before the page loads. */
    [EMBED_DATA_KEY]?: EmbedViews[EmbedView];
    ReactNativeWebView?: { postMessage: (message: string) => void };
  }
}

function tellApp(message: EmbedMessage) {
  window.ReactNativeWebView?.postMessage(JSON.stringify(message));
}

function subscribe(onChange: () => void) {
  window.addEventListener(EMBED_DATA_EVENT, onChange);
  return () => window.removeEventListener(EMBED_DATA_EVENT, onChange);
}

/** What the app handed this view, or null in a plain browser. */
export function useEmbedData<V extends EmbedView>(): EmbedViews[V] | null {
  return useSyncExternalStore(
    subscribe,
    // The app opens each view's page with that view's data.
    () => (window[EMBED_DATA_KEY] as EmbedViews[V] | undefined) ?? null,
    () => null,
  );
}

/** A ref for the page's content, which keeps the app told of its height. */
export function useReportedHeight() {
  return useCallback((node: HTMLElement | null) => {
    if (!node) return;
    const observer = new ResizeObserver(() =>
      tellApp({
        type: "height",
        height: Math.ceil(node.getBoundingClientRect().height),
      }),
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
}

let lastCallId = 0;

/** Ask the app to do something and wait for its answer. */
export function callApp<T>(
  method: EmbedCall["method"],
  args: unknown[],
): Promise<T> {
  const id = ++lastCallId;
  return new Promise((resolve, reject) => {
    const onReply = (event: Event) => {
      const reply = (event as CustomEvent<EmbedReply>).detail;
      if (reply.id !== id) return;
      window.removeEventListener(EMBED_REPLY_EVENT, onReply);
      if ("error" in reply) reject(new Error(reply.error));
      else resolve(reply.result as T);
    };
    window.addEventListener(EMBED_REPLY_EVENT, onReply);
    tellApp({ type: "call", id, method, args } as EmbedCall);
  });
}
