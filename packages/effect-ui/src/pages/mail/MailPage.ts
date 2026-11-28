import { Command, Component, Mount, Query, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Option, Queue, Schema, Stream } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import { MailGlyph } from "./icons";
import {
  BulkSummariesResponse,
  decodeEmailBody,
  decodeEntities,
  EmailPage,
  EmailSummary,
  formatTime,
  GmailMessageResponse,
  GmailMessagesResponse,
  GmailThreadResponse,
  groupEmails,
  messagesPath,
  parseEmail,
  sanitizeEmailHtml,
} from "./mailData";

/**
 * The Mail route, ported from
 * apps/web/src/features/mail/components/MailsPage.tsx, MailFrom.tsx,
 * ViewMail.tsx, GmailBody.tsx, useEmailGrouping, useEmailViewer,
 * useFetchEmailById, useInfiniteEmails and the formatTime/parseEmail helpers.
 * Classes, DOM shape, icon paths, grouping boundaries and time labels are
 * copied from the rendered React page.
 *
 * Not ported: the HeroUI tooltips on the row actions and the toolbar, the
 * reminder action (a no-op in React too), the AI tooltip, virtualization, the
 * AI-analysis card in the reader (HeroUI Chip and Accordion over a second
 * summary endpoint), and the Reply/Reply All composer (`ViewMail`'s TipTap
 * editor). The reader does not trap focus, lock body scroll or swipe.
 */

const OkResponse = Schema.Unknown;

export const EmailAction = Schema.Literals([
  "read",
  "unread",
  "star",
  "unstar",
  "archive",
  "trash",
]);

export type EmailAction = typeof EmailAction.Type;

/**
 * The list's pages, on `nextPageToken`: `useInfiniteEmails`'s
 * `getNextPageParam`. `items` dedupes by message id the way React's flat map
 * cannot, because React appends pages without an overlap check.
 */
export class ListEmails extends Query.InfiniteService<ListEmails>()(
  "Mail/ListEmails",
  {
    page: EmailPage,
    items: (page) => page.emails,
    key: (email) => email.id,
    cursor: Schema.String,
    next: (lastPage) => Option.fromNullishOr(lastPage.nextPageToken),
    error: ApiError,
    staleTime: "Infinity",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return (_args, cursor) => {
        const token = Option.getOrUndefined(cursor);
        return api
          .request(
            messagesPath(token ?? null),
            { method: "GET" },
            GmailMessagesResponse,
          )
          .pipe(
            Effect.map((response) => ({
              emails: response.messages,
              nextPageToken: response.nextPageToken ?? null,
            })),
          );
      };
    }),
  );
}

/** `useFetchEmailById`'s network path: `GET /gmail/message/{id}`. */
export class GetEmail extends Query.Service<GetEmail>()("Mail/GetEmail", {
  args: { id: Schema.String },
  success: Schema.NullOr(EmailSummary),
  error: ApiError,
  staleTime: "5 minutes",
}) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ id }) =>
        api
          .request(
            `/gmail/message/${encodeURIComponent(id)}`,
            { method: "GET" },
            GmailMessageResponse,
          )
          .pipe(Effect.map((response) => response.message));
    }),
  );
}

/** `useEmailViewer`'s thread fetch: `GET /gmail/thread/{id}`. */
export class GetEmailThread extends Query.Service<GetEmailThread>()(
  "Mail/GetEmailThread",
  {
    args: { threadId: Schema.String },
    success: Schema.Array(EmailSummary),
    error: ApiError,
    staleTime: "5 minutes",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ threadId }) =>
        api
          .request(
            `/gmail/thread/${encodeURIComponent(threadId)}`,
            { method: "GET" },
            GmailThreadResponse,
          )
          .pipe(Effect.map((response) => response.thread.messages ?? []));
    }),
  );
}

export class ListEmailAnalysis extends Query.Service<ListEmailAnalysis>()(
  "Mail/ListEmailAnalysis",
  {
    args: { ids: Schema.Array(Schema.String) },
    success: Schema.Array(Schema.String),
    error: ApiError,
    staleTime: "5 minutes",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ ids }) =>
        api
          .request(
            "/gmail/importance-summaries/bulk",
            { method: "POST", body: JSON.stringify({ message_ids: ids }) },
            BulkSummariesResponse,
          )
          .pipe(
            Effect.map((response) =>
              Object.keys(response.emails).filter(
                (id) => !!response.emails[id],
              ),
            ),
          );
    }),
  );
}

const ACTION_PATH: Record<EmailAction, string> = {
  read: "/gmail/mark-as-read",
  unread: "/gmail/mark-as-unread",
  star: "/gmail/star",
  unstar: "/gmail/unstar",
  archive: "/gmail/archive",
  trash: "/gmail/trash",
};

const withLabel = (
  email: EmailSummary,
  label: string,
  on: boolean,
): EmailSummary => {
  const labels = email.labelIds ?? [];
  const labelIds = on
    ? labels.includes(label)
      ? labels
      : [...labels, label]
    : labels.filter((current) => current !== label);
  return { ...email, labelIds };
};

const applyAction = (
  email: EmailSummary,
  action: EmailAction,
): EmailSummary => {
  switch (action) {
    case "read":
      return withLabel(email, "UNREAD", false);
    case "unread":
      return withLabel(email, "UNREAD", true);
    case "star":
      return withLabel(email, "STARRED", true);
    case "unstar":
      return withLabel(email, "STARRED", false);
    case "archive":
    case "trash":
      return email;
  }
};

const patchAction = (
  page: EmailPage,
  action: EmailAction,
  ids: readonly string[],
): EmailPage => {
  const selected = new Set(ids);
  if (action === "archive" || action === "trash") {
    return {
      ...page,
      emails: page.emails.filter((email) => !selected.has(email.id)),
    };
  }
  return {
    ...page,
    emails: page.emails.map((email) =>
      selected.has(email.id) ? applyAction(email, action) : email,
    ),
  };
};

/** One row action or bulk action: the same six Gmail endpoints. */
export class ApplyEmailAction extends Command.Service<ApplyEmailAction>()(
  "Mail/ApplyEmailAction",
  {
    args: { action: EmailAction, ids: Schema.Array(Schema.String) },
    invalidates: () => [ListEmails],
    optimistic: ({ action, ids }) => [
      ListEmails.patch({}, (page) => patchAction(page, action, ids)),
    ],
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ action, ids }) =>
        api
          .request(
            ACTION_PATH[action],
            { method: "POST", body: JSON.stringify({ message_ids: ids }) },
            OkResponse,
          )
          .pipe(
            Effect.match({
              onSuccess: () => Component.noop,
              onFailure: () => Component.noop,
            }),
          );
    }),
  );
}

/** Retry on the failure screen: React reloads the page; this refetches. */
export class ReloadEmails extends Command.Service<ReloadEmails>()(
  "Mail/ReloadEmails",
  {
    invalidates: () => [ListEmails],
  },
) {
  static readonly layer = this.toLayer(() => Effect.succeed(Component.noop));
}

/** The open reader and the thread it was opened from, or nothing. */
export const MailReader = Schema.NullOr(
  Schema.Struct({
    id: Schema.String,
    threadId: Schema.NullOr(Schema.String),
  }),
);

export type MailReader = typeof MailReader.Type;

export const MailMessage = UiSchema.TaggedEnum({
  ToggledSelection: { id: Schema.String },
  ClearedSelection: {},
  RequestedBulkAction: {
    action: EmailAction,
    ids: Schema.Array(Schema.String),
  },
  RequestedRowAction: { action: EmailAction, id: Schema.String },
  RequestedRetry: {},
  RequestedLoadMore: {},
  RequestedOpen: {
    id: Schema.String,
    unread: Schema.Boolean,
    threadId: Schema.optional(Schema.String),
  },
  RequestedClose: {},
  ViewportChanged: {
    mobile: Schema.Boolean,
    height: Schema.Number,
  },
});

type MailH = H<typeof MailMessage.Type>;

type MailViewport = {
  readonly mobile: boolean;
  readonly height: number;
};

const MOBILE_QUERY = "(max-width: 600px)";

const viewportNow = (): MailViewport => {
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

/**
 * `useUrlEmailSelection`'s reading half: the drawer opens for `?emailId=`.
 * A deep link has no thread, exactly as React's `openEmail` never ran.
 */
const OPEN_EMAIL_PARAM = "emailId";

const readerFromUrl = (): MailReader => {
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

// HeroUI Button base + size sm + isIconOnly, computed from the theme.
const BUTTON_BASE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none outline-solid outline-transparent select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none";

const ICON_BUTTON_SM = `${BUTTON_BASE} px-0 !gap-0 text-tiny gap-2 rounded-small min-w-8 w-8 h-8`;

const TOOLBAR_DEFAULT = `${ICON_BUTTON_SM} bg-transparent text-default-foreground hover:bg-default/40`;
const TOOLBAR_WARNING = `${ICON_BUTTON_SM} bg-transparent text-warning hover:bg-warning/20`;
const TOOLBAR_DANGER = `${ICON_BUTTON_SM} bg-transparent text-danger hover:bg-danger/20`;

// HeroUI Button size="sm" color="default" variant="flat".
const CLEAR_SELECTION_BUTTON = `${BUTTON_BASE} px-3 min-w-16 h-8 text-tiny gap-2 rounded-small bg-default/40 text-default-700 hover:opacity-hover`;

// HeroUI Button color="primary" variant="flat" at the default size.
const RETRY_BUTTON = `${BUTTON_BASE} px-4 min-w-20 h-10 text-small gap-2 rounded-medium bg-primary/20 text-primary-600 hover:opacity-hover`;

/** GAIA's logo spinner, the React page's loading state. */
const MailSpinner = (h: MailH) =>
  h.div
    .class("animate-spin")
    .children(
      h.img
        .attr("alt", "GAIA Logo")
        .attr("src", "/images/logos/logo.webp")
        .attr("width", "30")
        .attr("height", "30"),
    );

const SectionHeader = (
  h: MailH,
  label: string,
  top: number,
  itemSize: number,
) =>
  h.div
    .class(
      "relative flex h-full w-full items-center px-4 text-sm text-foreground/70 backdrop-blur-xs sm:px-1",
    )
    .style({
      position: "absolute",
      left: "0",
      top: `${top}px`,
      height: `${itemSize}px`,
      width: "100%",
    })
    .children(
      label,
      h.div.class(
        "absolute bottom-4 h-[1px] w-full border-none bg-white/20 outline-hidden sm:bottom-2",
      ),
    );

const TimeCell = (h: MailH, email: EmailSummary, hasAnalysis: boolean) =>
  h.div
    .class(
      "col-span-1 mt-1 flex min-h-fit items-center gap-2 text-right text-sm opacity-50 sm:mt-0",
    )
    .children(
      hasAnalysis
        ? h.div.class("flex items-center justify-center").children(
            MailGlyph(h, "Sparkles", {
              size: 16,
              color: "#00bbff",
              fill: "#00bbff",
              className: "drop-shadow-md",
            }),
          )
        : null,
      formatTime(email.time),
    );

const ROW_ACTION_BUTTON =
  "flex h-6 w-6 cursor-pointer items-center justify-center";

const EmailRowActions = (
  h: MailH,
  email: EmailSummary,
  isUnread: boolean,
  isStarred: boolean,
) =>
  h.div
    .class(
      "absolute right-0 z-20 flex h-fit w-fit items-center gap-1 rounded-lg bg-zinc-900 p-2 text-sm text-zinc-300 opacity-0 group-hover:opacity-100",
    )
    .children(
      h.button
        .attr("type", "button")
        .attr("aria-label", "Star")
        .class(ROW_ACTION_BUTTON)
        .on(
          "click",
          MailMessage.RequestedRowAction({
            action: isStarred ? "unstar" : "star",
            id: email.id,
          }),
        )
        .children(
          MailGlyph(h, "Star", {
            size: 19,
            color: "orange",
            fill: isStarred ? "orange" : "transparent",
          }),
        ),
      h.button
        .attr("type", "button")
        .attr("aria-label", "Archive")
        .class(ROW_ACTION_BUTTON)
        .on(
          "click",
          MailMessage.RequestedRowAction({ action: "archive", id: email.id }),
        )
        .children(MailGlyph(h, "Archive01", { size: 19 })),
      h.button
        .attr("type", "button")
        .attr("aria-label", "Move to Trash")
        .class(ROW_ACTION_BUTTON)
        .on(
          "click",
          MailMessage.RequestedRowAction({ action: "trash", id: email.id }),
        )
        .children(MailGlyph(h, "Delete02", { size: 19, color: "red" })),
      h.button
        .attr("type", "button")
        .attr("aria-label", isUnread ? "Mark as Read" : "Mark as Unread")
        .class(ROW_ACTION_BUTTON)
        .on(
          "click",
          MailMessage.RequestedRowAction({
            action: isUnread ? "read" : "unread",
            id: email.id,
          }),
        )
        .children(
          MailGlyph(h, isUnread ? "CheckmarkSquare03" : "Square", { size: 19 }),
        ),
      // React's Set Reminder button only stops the click; it opens nothing.
      h.button
        .attr("type", "button")
        .attr("aria-label", "Set Reminder")
        .class(ROW_ACTION_BUTTON)
        .children(MailGlyph(h, "Timer02", { size: 19 })),
    );

const EmailRow = (
  h: MailH,
  email: EmailSummary,
  top: number,
  itemSize: number,
  mobile: boolean,
  selected: boolean,
  hasAnalysis: boolean,
) => {
  const isUnread = email.labelIds?.includes("UNREAD") === true;
  const isStarred = email.labelIds?.includes("STARRED") === true;
  const from = parseEmail(email.from);

  return h.div
    .key(email.id)
    .class(
      `group relative grid w-full cursor-pointer gap-1 p-2 px-4 transition-all duration-200 hover:bg-primary/20 hover:text-primary sm:gap-2 sm:px-1 ${
        isUnread ? "font-medium" : "font-normal text-foreground-400"
      } sm:grid-cols-[auto_0.3fr_1fr_auto] sm:items-center`,
    )
    .style({
      position: "absolute",
      left: "0",
      top: `${top}px`,
      height: `${itemSize}px`,
      width: "100%",
    })
    .children(
      h.button
        .attr("type", "button")
        .attr("aria-label", `Open email: ${email.subject}`)
        .class("absolute inset-0 z-10")
        .on(
          "click",
          MailMessage.RequestedOpen({
            id: email.id,
            unread: isUnread,
            ...(email.threadId ? { threadId: email.threadId } : {}),
          }),
        ),
      h.button
        .attr("type", "button")
        .class("relative z-20 flex items-center justify-center px-2")
        .attr("aria-label", selected ? "Deselect email" : "Select email")
        .on("click", MailMessage.ToggledSelection({ id: email.id }))
        .children(
          selected
            ? MailGlyph(h, "CheckmarkSquare03", {
                className: "h-5 w-5 cursor-pointer text-primary",
              })
            : MailGlyph(h, "Square", {
                className:
                  "h-5 w-5 cursor-pointer opacity-60 hover:opacity-100",
              }),
        ),
      mobile
        ? [
            h.div
              .class("col-span-1 min-h-fit truncate text-lg sm:block")
              .children(from.name ? from.name : from.email),
            TimeCell(h, email, hasAnalysis),
            h.div
              .class("col-span-2 min-h-fit w-full truncate sm:col-span-1")
              .children(email.subject),
          ]
        : [
            h.div
              .class("col-span-1 min-h-fit truncate pl-2 sm:block")
              .children(from.name ? from.name : from.email),
            h.div
              .class("col-span-2 min-h-fit w-full truncate sm:col-span-1")
              .children(email.subject),
            TimeCell(h, email, hasAnalysis),
            EmailRowActions(h, email, isUnread, isStarred),
          ],
    );
};

const SelectionToolbar = (h: MailH, selected: readonly string[]) =>
  h.div
    .class(
      "absolute top-0 right-0 left-0 z-10 flex items-center justify-between rounded-md bg-zinc-900 px-1 py-1 text-white backdrop-blur-xl",
    )
    .children(
      h.div.class("flex items-center gap-2").children(
        h.button
          .attr("type", "button")
          .class(CLEAR_SELECTION_BUTTON)
          .on("click", MailMessage.ClearedSelection())
          .children(MailGlyph(h, "Cancel01", { size: 16 }), "Clear selection"),
        h.span.class("font-medium").children(`${selected.length} selected`),
      ),
      h.div.class("flex items-center gap-2").children(
        h.button
          .attr("type", "button")
          .attr("aria-label", "Mark as read")
          .class(TOOLBAR_DEFAULT)
          .on(
            "click",
            MailMessage.RequestedBulkAction({
              action: "read",
              ids: selected,
            }),
          )
          .children(MailGlyph(h, "CheckmarkSquare03", { size: 16 })),
        h.button
          .attr("type", "button")
          .attr("aria-label", "Mark as unread")
          .class(TOOLBAR_DEFAULT)
          .on(
            "click",
            MailMessage.RequestedBulkAction({
              action: "unread",
              ids: selected,
            }),
          )
          .children(MailGlyph(h, "Square", { size: 16 })),
        h.button
          .attr("type", "button")
          .attr("aria-label", "Star")
          .class(TOOLBAR_WARNING)
          .on(
            "click",
            MailMessage.RequestedBulkAction({
              action: "star",
              ids: selected,
            }),
          )
          .children(MailGlyph(h, "Star", { size: 16 })),
        h.button
          .attr("type", "button")
          .attr("aria-label", "Archive")
          .class(TOOLBAR_DEFAULT)
          .on(
            "click",
            MailMessage.RequestedBulkAction({
              action: "archive",
              ids: selected,
            }),
          )
          .children(MailGlyph(h, "Archive01", { size: 16 })),
        h.button
          .attr("type", "button")
          .attr("aria-label", "Move to trash")
          .class(TOOLBAR_DANGER)
          .on(
            "click",
            MailMessage.RequestedBulkAction({
              action: "trash",
              ids: selected,
            }),
          )
          .children(MailGlyph(h, "Delete02", { size: 16 })),
      ),
    );

// HeroUI Avatar size="sm" (default colour and radius) and User, from the theme.
const AVATAR_SM =
  "flex relative justify-center items-center box-border overflow-hidden align-middle text-white z-0 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 bg-default text-default-foreground w-8 h-8 text-tiny rounded-full";
const AVATAR_IMG =
  "flex object-cover w-full h-full transition-opacity !duration-500 opacity-0 data-[loaded=true]:opacity-100";
const USER_BASE =
  "inline-flex items-center justify-center gap-2 rounded-small outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2";
const USER_NAME = "text-small text-inherit font-medium";
const USER_DESCRIPTION = "text-tiny text-foreground-400 text-gray-400";

/** HeroUI `User` with the same `avatarProps` and `classNames` the reader passes. */
const MailUser = (h: MailH, email: EmailSummary) => {
  const from = parseEmail(email.from);

  return h.div
    .class(USER_BASE)
    .children(
      h.div
        .class(AVATAR_SM)
        .children(
          h.img
            .attr("alt", "")
            .attr("src", "/images/avatars/default.webp")
            .attr("data-loaded", "true")
            .class(AVATAR_IMG),
        ),
      h.div
        .class("inline-flex flex-col items-start")
        .children(
          h.span.class(USER_NAME).children(from.name),
          h.span.class(USER_DESCRIPTION).children(from.email),
        ),
    );
};

/**
 * `GmailBody`: an empty white box when the message carries no HTML, filled from
 * its shadow root by `InjectMailBody` once the hooks resolve.
 */
const MailBody = (h: MailH, email: EmailSummary) =>
  h.div
    .class("relative w-full overflow-auto shadow-md")
    .children(
      h.div
        .class("w-full bg-white p-4 text-black")
        .onMount(InjectMailBody({ html: decodeEmailBody(email) ?? "" })),
    );

const MailSnippet = (h: MailH, snippet: string) =>
  h.div
    .class("text-md text-muted-foreground")
    .children(decodeEntities(snippet));

const ThreadSnippet = (h: MailH, snippet: string) =>
  h.div
    .class("text-muted-foreground mb-2 text-sm")
    .children(decodeEntities(snippet));

/** One card of `ThreadMessages`; its Reply button opens the TipTap composer. */
const ThreadMessage = (h: MailH, message: EmailSummary, current: boolean) =>
  h.div
    .key(message.id)
    .class(
      `rounded-lg p-4 ${current ? "bg-zinc-800" : "bg-zinc-900"} border-l-2 ${
        current ? "border-primary" : "border-zinc-700"
      }`,
    )
    .children(
      h.div
        .class("mb-2 flex items-start justify-between")
        .children(
          MailUser(h, message),
          h.div
            .class("text-xs text-gray-400")
            .children(new Date(message.time).toLocaleString()),
        ),
      message.snippet ? ThreadSnippet(h, message.snippet) : null,
      h.div.class("mt-2").children(MailBody(h, message)),
    );

const findSummary = (
  emails: AsyncResult.AsyncResult<
    { readonly items: readonly EmailSummary[] },
    ApiError
  >,
  id: string,
): EmailSummary | null =>
  AsyncResult.isSuccess(emails)
    ? (emails.value.items.find((email) => email.id === id) ?? null)
    : null;

/**
 * `ViewMail`'s drawer. The overlay and panel copy vaul's DOM and classes; the
 * header's AI Analysis, Reply and Reply All buttons are left out with the
 * analysis card and the TipTap composer they open.
 */
const MailReaderView = (
  h: MailH,
  reader: NonNullable<MailReader>,
  summary: EmailSummary | null,
  detail: EmailSummary | null,
  thread: readonly EmailSummary[] | null,
  loadingThread: boolean,
) => {
  const mail = summary ?? detail;
  const body =
    summary !== null && decodeEmailBody(summary) !== null
      ? summary
      : (detail ?? summary);
  const messages =
    thread === null
      ? []
      : [...thread].sort(
          (a, b) => new Date(a.time).getTime() - new Date(b.time).getTime(),
        );

  return h.div.onMount(SyncMailUrl({ id: reader.id })).children(
    h.div
      .class("fixed inset-0 bg-black/40 backdrop-blur-md")
      .attr("data-vaul-overlay", "")
      .attr("data-state", "open"),
    h.div
      .class(
        "fixed top-2 right-0 bottom-2 z-10 flex w-screen outline-hidden sm:w-[50vw]",
      )
      .attr("data-vaul-drawer", "")
      .attr("data-vaul-drawer-direction", "right")
      .attr("data-vaul-custom-container", "false")
      .attr("data-state", "open")
      .attr("role", "dialog")
      .attr("aria-modal", "true")
      .attr("aria-labelledby", "mail-reader-title")
      .attr("aria-describedby", "mail-reader-description")
      .style({ "--initial-transform": "calc(100% + 8px)" })
      .onMount(
        WatchMailEscape().pipe(Mount.map(() => MailMessage.RequestedClose())),
      )
      .children(
        h.div
          .class(
            "relative flex h-full w-full grow flex-col overflow-y-auto rounded-l-2xl bg-zinc-900 p-6 pt-4",
          )
          .children(
            h.div.class("mb-2 flex w-full justify-end").children(
              h.div
                .class("cursor-pointer")
                .attr("role", "button")
                .attr("tabindex", "0")
                .attr("aria-label", "Close")
                .on("click", MailMessage.RequestedClose())
                .children(MailGlyph(h, "Cancel01", { size: 18 })),
            ),
            mail?.subject
              ? h.h2
                  .attr("id", "mail-reader-title")
                  .class("font-medium text-foreground")
                  .children(mail.subject)
              : null,
            h.p
              .attr("id", "mail-reader-description")
              .class("space-y-4 text-foreground-600")
              .children(
                loadingThread
                  ? h.div
                      .class("flex items-center justify-center py-4")
                      .children(
                        MailSpinner(h),
                        h.span
                          .class("ml-2")
                          .children("Loading conversation..."),
                      )
                  : null,
                messages.length > 0
                  ? h.div
                      .class("mt-4 space-y-6")
                      .children(
                        messages.map((message) =>
                          ThreadMessage(h, message, message.id === reader.id),
                        ),
                      )
                  : mail
                    ? [
                        mail.snippet ? MailSnippet(h, mail.snippet) : null,
                        MailUser(h, mail),
                        h.div.children(
                          h.hr.class("my-4 border-gray-700"),
                          MailBody(h, body ?? mail),
                        ),
                      ]
                    : null,
              ),
          ),
      ),
  );
};

const LoadErrorState = (h: MailH) =>
  h.div
    .class(
      "flex h-full w-full flex-col items-center justify-center gap-4 text-center",
    )
    .children(
      h.div.children(
        h.h3
          .class("text-lg font-medium text-white")
          .children("Failed to load emails"),
        h.p
          .class("mt-1 text-sm text-gray-400")
          .children("Check your internet connection and try again"),
      ),
      h.button
        .attr("type", "button")
        .class(RETRY_BUTTON)
        .on("click", MailMessage.RequestedRetry())
        .children("Retry"),
    );

const MailPageDef = Html.component({
  name: "MailPage",
  model: Schema.Struct({
    selected: Schema.Array(Schema.String),
    mobile: Schema.Boolean,
    height: Schema.Number,
    reader: MailReader,
  }),
  message: MailMessage,
  queries: {
    emails: { query: ListEmails, args: () => ({}) },
    analysis: {
      query: ListEmailAnalysis,
      args: ({ queries }) =>
        AsyncResult.isSuccess(queries.emails)
          ? { ids: queries.emails.value.items.map((email) => email.id) }
          : undefined,
    },
    // `useFetchEmailById` prefers the list row; the network call is only for a
    // row without a body to show, or an id the list never loaded.
    opened: {
      query: GetEmail,
      args: ({ model, queries }) => {
        if (model.reader === null) return undefined;
        const summary = findSummary(queries.emails, model.reader.id);
        return summary !== null && decodeEmailBody(summary) !== null
          ? undefined
          : { id: model.reader.id };
      },
    },
    thread: {
      query: GetEmailThread,
      args: ({ model }) => {
        const threadId = model.reader?.threadId;
        return threadId ? { threadId } : undefined;
      },
    },
  },
});

export const MailPageNoDeps = MailPageDef.make({
  init: () => ({
    selected: [],
    mobile: viewportNow().mobile,
    height: viewportNow().height,
    reader: readerFromUrl(),
  }),

  update: {
    ToggledSelection: ($, { id }) =>
      $.evolve({
        selected: $.model.selected.includes(id)
          ? $.model.selected.filter((current) => current !== id)
          : [...$.model.selected, id],
      }),
    ClearedSelection: ($) => $.evolve({ selected: [] }),
    RequestedBulkAction: ($, { action, ids }) =>
      $.evolve({ selected: [] }).run(ApplyEmailAction.make({ action, ids })),
    RequestedRowAction: ($, { action, id }) =>
      $.run(ApplyEmailAction.make({ action, ids: [id] })),
    RequestedRetry: ($) => $.run(ReloadEmails.make()),
    RequestedLoadMore: ($) => $.loadMore("emails"),
    RequestedOpen: ($, { id, unread, threadId }) => {
      const opened = $.evolve({
        reader: { id, threadId: threadId ?? null },
      });
      return unread
        ? opened.run(ApplyEmailAction.make({ action: "read", ids: [id] }))
        : opened;
    },
    RequestedClose: ($) => $.evolve({ reader: null }),
    ViewportChanged: ($, { mobile, height }) => $.evolve({ mobile, height }),
  },

  view: (h, model) =>
    AsyncResult.match(h.queries.emails, {
      onInitial: () =>
        h.div
          .class("flex h-full w-full items-center justify-center")
          .children(MailSpinner(h)),
      onFailure: () => LoadErrorState(h),
      onSuccess: ({ value: list }) => {
        const emails = list.items;
        const items = groupEmails(emails);
        const itemSize = model.mobile ? 70 : 55;
        // React's `itemCount` adds one loader row whenever the page holds an
        // email, so its scroll height is one row taller than the visible list.
        const rowCount = items.length + (emails.length > 0 ? 1 : 0);
        const analysis = new Set(
          AsyncResult.isSuccess(h.queries.analysis)
            ? h.queries.analysis.value
            : [],
        );
        const reader = model.reader;
        const thread = AsyncResult.isSuccess(h.queries.thread)
          ? h.queries.thread.value
          : null;

        return h.div
          .class("relative h-full w-full")
          .onMount(
            WatchMailViewport().pipe(
              Mount.map((viewport: MailViewport) =>
                MailMessage.ViewportChanged(viewport),
              ),
            ),
          )
          .children(
            model.selected.length > 0
              ? SelectionToolbar(h, model.selected)
              : null,
            h.div
              .class("overflow-x-hidden! rounded-xl")
              .style({
                position: "relative",
                height: `${model.height}px`,
                width: "100%",
                overflow: "auto",
                willChange: "transform",
                direction: "ltr",
              })
              .onMount(
                WatchMailScroll({
                  enabled: list.more._tag === "Available",
                }).pipe(Mount.map(() => MailMessage.RequestedLoadMore())),
              )
              .children(
                h.div
                  .style({
                    height: `${rowCount * itemSize}px`,
                    width: "100%",
                  })
                  .children(
                    items.map((item, index) =>
                      item.type === "header"
                        ? SectionHeader(
                            h,
                            item.label,
                            index * itemSize,
                            itemSize,
                          )
                        : EmailRow(
                            h,
                            item.email,
                            index * itemSize,
                            itemSize,
                            model.mobile,
                            model.selected.includes(item.email.id),
                            analysis.has(item.email.id),
                          ),
                    ),
                    emails.length > 0 && list.more._tag !== "End"
                      ? h.div
                          .class("flex items-center justify-center")
                          .style({
                            position: "absolute",
                            left: "0",
                            top: `${items.length * itemSize}px`,
                            height: `${itemSize}px`,
                            width: "100%",
                          })
                          .children(MailSpinner(h))
                      : null,
                  ),
              ),
            reader === null
              ? null
              : MailReaderView(
                  h,
                  reader,
                  findSummary(h.queries.emails, reader.id),
                  AsyncResult.isSuccess(h.queries.opened)
                    ? h.queries.opened.value
                    : null,
                  thread,
                  reader.threadId !== null &&
                    AsyncResult.isInitial(h.queries.thread),
                ),
          );
      },
    }),
});

export const MailPage = MailPageNoDeps.pipe(
  Component.provide([
    ListEmails.layer,
    ListEmailAnalysis.layer,
    GetEmail.layer,
    GetEmailThread.layer,
    ApplyEmailAction.layer,
    ReloadEmails.layer,
  ]),
);
