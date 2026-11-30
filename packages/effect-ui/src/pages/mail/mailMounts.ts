import { Component, Mount } from "@effect/ui";
import { Effect, Queue, Schema, Stream } from "effect";
import type { MailReader } from "./mail.types";
import { sanitizeEmailHtml } from "./mailData";

/**
 * `useUrlEmailSelection`'s reading half: the drawer opens for `?emailId=`.
 * A deep link has no thread, exactly as React's `openEmail` never ran.
 */
const OPEN_EMAIL_PARAM = "emailId";

export const readerFromUrl = (): MailReader => {
  if (typeof window === "undefined") return null;
  const id = new URLSearchParams(window.location.search).get(OPEN_EMAIL_PARAM);
  return id ? { id, threadId: null } : null;
};

const setReaderInUrl = (id: string | null): void => {
  const url = new URL(window.location.href);
  const current = url.searchParams.get(OPEN_EMAIL_PARAM);
  if (current === id) return;
  if (id === null) url.searchParams.delete(OPEN_EMAIL_PARAM);
  else url.searchParams.set(OPEN_EMAIL_PARAM, id);
  window.history.replaceState(window.history.state, "", url);
};

/**
 * The infinite loader's trigger without react-window: `InfiniteLoader` asks for
 * the next page when its last row is rendered, and at once when every row fits.
 */
export const WatchMailScroll = Mount.makeStream(
  "Mail/WatchMailScroll",
  { args: { enabled: Schema.Boolean } },
  (node: HTMLElement, initial, changes) =>
    Stream.callback<void>((queue) => {
      let armed = initial.enabled;

      const atEnd = () =>
        node.scrollTop + node.clientHeight >= node.scrollHeight - 1;

      const check = () => {
        if (!armed || !atEnd()) return;
        armed = false;
        Queue.offerUnsafe(queue, undefined);
      };

      return Effect.gen(function* () {
        yield* Effect.acquireRelease(
          Effect.sync(() => {
            node.addEventListener("scroll", check, { passive: true });
          }),
          () =>
            Effect.sync(() => {
              node.removeEventListener("scroll", check);
            }),
        );

        yield* Stream.runForEach(changes, ({ enabled }) =>
          Effect.sync(() => {
            armed = enabled;
            if (enabled) check();
          }),
        ).pipe(Effect.forkScoped);

        check();
      });
    }),
);

/** Keeps `?emailId=` in step with the open reader, and clears it on close. */
export const SyncMailUrl = Mount.makeStream(
  "Mail/SyncMailUrl",
  { args: { id: Schema.String } },
  (_node: HTMLElement, initial, changes) => {
    if (typeof window === "undefined") return Stream.empty;

    return Stream.concat(Stream.succeed(initial), changes).pipe(
      Stream.mapEffect(({ id }) =>
        Effect.sync(() => {
          setReaderInUrl(id);
          return Component.noop;
        }),
      ),
      Stream.ensuring(Effect.sync(() => setReaderInUrl(null))),
    );
  },
);

/** The vaul drawer's Escape close. */
export const WatchMailEscape = Mount.makeStream(
  "Mail/WatchMailEscape",
  {},
  (_node: HTMLElement) => {
    if (typeof document === "undefined") return Stream.empty;

    return Stream.callback<boolean>((queue) => {
      const onKeyDown = (event: KeyboardEvent) => {
        if (event.key === "Escape") Queue.offerUnsafe(queue, true);
      };

      return Effect.acquireRelease(
        Effect.sync(() => document.addEventListener("keydown", onKeyDown)),
        () =>
          Effect.sync(() => document.removeEventListener("keydown", onKeyDown)),
      );
    });
  },
);

/**
 * `GmailBody`'s layout effect: the sanitized message HTML goes into an open
 * shadow root, so the email's own CSS cannot restyle the page.
 */
export const InjectMailBody = Mount.makeStream(
  "Mail/InjectMailBody",
  { args: { html: Schema.String }, beforeCommit: true },
  (node: HTMLElement, initial, changes) =>
    Stream.concat(Stream.succeed(initial), changes).pipe(
      Stream.mapEffect(({ html }) =>
        Effect.sync(() => {
          const root = node.shadowRoot ?? node.attachShadow({ mode: "open" });
          const wrapper = document.createElement("div");
          wrapper.innerHTML = sanitizeEmailHtml(html);
          root.replaceChildren(wrapper);
          return Component.noop;
        }),
      ),
    ),
);
