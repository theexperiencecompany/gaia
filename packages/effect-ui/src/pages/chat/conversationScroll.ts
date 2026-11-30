import { Mount } from "@effect/ui";
import { Effect, Stream } from "effect";

/**
 * The transcript's initial position and stick-to-bottom behaviour, replacing
 * `MessageScrollerProvider autoScroll defaultScrollPosition="end"`.
 *
 * A MutationObserver is the subscription here: the scroller has no message to
 * send, it only re-reads its own height whenever the transcript changes. The
 * mount's Scope owns the observer and the scroll listener, so both are
 * released when the route unmounts.
 */
export const ScrollToEnd = Mount.makeStream(
  "Chat/ScrollToEnd",
  {},
  (node: HTMLElement) =>
    Stream.callback<never>((_queue) =>
      Effect.gen(function* () {
        yield* Effect.acquireRelease(
          Effect.sync(() => {
            let stick = true;
            // The reader detaches by scrolling up; returning to the bottom
            // re-attaches, as the React scroller does.
            const onScroll = (): void => {
              stick =
                node.scrollHeight - node.scrollTop - node.clientHeight < 32;
            };
            const scroll = (): void => {
              if (stick) node.scrollTop = node.scrollHeight;
            };

            node.addEventListener("scroll", onScroll, { passive: true });
            scroll();

            const observer = new MutationObserver(scroll);
            observer.observe(node, {
              childList: true,
              subtree: true,
              characterData: true,
            });

            // Images and webfonts settle after the first mutation batch and
            // grow the content, so height changes re-pin the bottom too.
            const resize =
              typeof ResizeObserver === "undefined"
                ? null
                : new ResizeObserver(scroll);
            if (resize !== null) {
              resize.observe(node);
              const content = node.firstElementChild;
              if (content !== null) resize.observe(content);
            }

            return () => {
              observer.disconnect();
              resize?.disconnect();
              node.removeEventListener("scroll", onScroll);
            };
          }),
          (cleanup) => Effect.sync(cleanup),
        );

        // The stream never emits; it stays open for the element's lifetime.
        yield* Effect.never;
      }),
    ),
);
