import { Mount } from "@effect/ui";
import { Effect, Queue, Stream } from "effect";

export type MailViewport = {
  readonly mobile: boolean;
  readonly height: number;
};

const MOBILE_QUERY = "(max-width: 600px)";

export const viewportNow = (): MailViewport => {
  if (typeof window === "undefined") return { mobile: false, height: 600 };
  const mobile =
    typeof window.matchMedia === "function"
      ? window.matchMedia(MOBILE_QUERY).matches
      : false;
  return { mobile, height: Math.max(300, window.innerHeight - 50) };
};

/**
 * Tracks the two viewport values the React page reads: `useMediaQuery`'s
 * mobile branch and the post-mount `window.innerHeight - 50` list height.
 */
export const WatchMailViewport = Mount.makeStream(
  "Mail/WatchMailViewport",
  {},
  (_node: HTMLElement, _args, changes) => {
    if (
      typeof window === "undefined" ||
      typeof window.matchMedia !== "function"
    )
      return Stream.empty;

    return Stream.callback<MailViewport>((queue) => {
      const media = window.matchMedia(MOBILE_QUERY);
      let last = "";

      const emit = () => {
        const viewport = viewportNow();
        const key = `${viewport.mobile}:${viewport.height}`;
        if (key === last) return;
        last = key;
        Queue.offerUnsafe(queue, viewport);
      };

      return Effect.gen(function* () {
        yield* Effect.acquireRelease(
          Effect.sync(() => {
            const onChange = () => emit();
            window.addEventListener("resize", onChange);
            media.addEventListener("change", onChange);
            return onChange;
          }),
          (onChange) =>
            Effect.sync(() => {
              window.removeEventListener("resize", onChange);
              media.removeEventListener("change", onChange);
            }),
        );

        emit();

        yield* Stream.runForEach(changes, () => Effect.sync(emit)).pipe(
          Effect.forkScoped,
        );
      });
    });
  },
);
