import { Mount } from "@effect/ui";
import { Effect, Queue, Stream } from "effect";

// ---------------------------------------------------------------------------
// Comparison reveal
// ---------------------------------------------------------------------------

/** The scroll trigger LargeHeader's TextSoftBlurIn/SoftBlurInBlock wait for. */
export const WatchComparison = Mount.makeStream(
  "Pricing/WatchComparison",
  {},
  (node: HTMLElement) => {
    if (
      typeof window === "undefined" ||
      typeof IntersectionObserver === "undefined"
    ) {
      return Stream.succeed(true);
    }

    return Stream.callback<boolean>((queue) =>
      Effect.gen(function* () {
        yield* Effect.acquireRelease(
          Effect.sync(() => {
            let observer: IntersectionObserver | null = null;
            observer = new IntersectionObserver(
              ([entry]) => {
                if (entry?.isIntersecting !== true) return;
                observer?.disconnect();
                Queue.offerUnsafe(queue, true);
              },
              { threshold: 0.15 },
            );
            observer.observe(node);
            return observer;
          }),
          (observer) => Effect.sync(() => observer.disconnect()),
        );
        yield* Effect.never;
      }),
    );
  },
);
