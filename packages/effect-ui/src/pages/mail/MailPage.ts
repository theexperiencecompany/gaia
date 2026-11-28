import { Command, Component, Mount, Query, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Queue, Schema, Stream } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import { MailGlyph } from "./icons";

/**
 * The Mail list, ported 1:1 from
 * apps/web/src/features/mail/components/MailsPage.tsx, MailFrom.tsx,
 * useEmailGrouping and the formatTime/parseEmail helpers. Classes, DOM shape,
 * icon paths, grouping boundaries and time labels are copied from the rendered
 * React page.
 *
 * Not ported: the reader (`ViewMail`, a client-only TipTap modal), the HeroUI
 * tooltips on the row actions and the toolbar, the reminder action (a no-op in
 * React too), the AI tooltip, virtualization and pagination. The list loads
 * the first page (20 emails), exactly like the React page's first screen.
 */

/** The canonical first page the web store fetches. */
export const MAIL_PAGE_SIZE = 20;

/** One Gmail message as the list reads it. */
export const EmailSummary = Schema.Struct({
  id: Schema.String,
  from: Schema.String,
  subject: Schema.String,
  time: Schema.String,
  labelIds: Schema.optional(Schema.Array(Schema.String)),
});

export type EmailSummary = typeof EmailSummary.Type;

/** One `GET /gmail/messages` page. */
export const EmailPage = Schema.Struct({
  emails: Schema.Array(EmailSummary),
  nextPageToken: Schema.NullOr(Schema.String),
});

export type EmailPage = typeof EmailPage.Type;

const GmailMessagesResponse = Schema.Struct({
  messages: Schema.Array(EmailSummary),
  nextPageToken: Schema.optional(Schema.NullOr(Schema.String)),
});

const BulkSummariesResponse = Schema.Struct({
  emails: Schema.Record(Schema.String, Schema.Unknown),
});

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

export class ListEmails extends Query.Service<ListEmails>()("Mail/ListEmails", {
  success: EmailPage,
  error: ApiError,
  staleTime: "Infinity",
}) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api
          .request(
            `/gmail/messages?max_results=${MAIL_PAGE_SIZE}`,
            { method: "GET" },
            GmailMessagesResponse,
          )
          .pipe(
            Effect.map((response) => ({
              emails: response.messages,
              nextPageToken: response.nextPageToken ?? null,
            })),
          );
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

export const MailMessage = UiSchema.TaggedEnum({
  ToggledSelection: { id: Schema.String },
  ClearedSelection: {},
  RequestedBulkAction: {
    action: EmailAction,
    ids: Schema.Array(Schema.String),
  },
  RequestedRowAction: { action: EmailAction, id: Schema.String },
  RequestedRetry: {},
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

const parseEmail = (
  from: string | undefined,
): { readonly name: string; readonly email: string } => {
  if (!from) return { name: "", email: "" };

  const match = from.match(/^(.*?)\s*<(.+?)>$/) || from.match(/(.+)/);

  if (match) {
    return {
      name: match[1] ? match[1].trim().replace(/^"|"$/g, "") : "",
      email: match[2] || "",
    };
  }

  return { name: "", email: from };
};

const formatTime = (timestamp: string): string => {
  const date = new Date(timestamp);
  const now = new Date();

  const diffSeconds = Math.floor((now.getTime() - date.getTime()) / 1000);
  const diffMinutes = Math.floor(diffSeconds / 60);
  const diffHours = Math.floor(diffMinutes / 60);
  const diffDays = Math.floor(diffHours / 24);
  const diffMonths =
    now.getMonth() -
    date.getMonth() +
    12 * (now.getFullYear() - date.getFullYear());
  const diffYears = now.getFullYear() - date.getFullYear();

  if (diffSeconds < 60) return "Just now";
  if (diffMinutes < 60) return `${diffMinutes}m ago`;
  if (diffHours < 24) return `${diffHours}h ago`;
  if (diffDays < 7) return `${diffDays}d ago`;
  if (diffMonths < 1)
    return date.toLocaleDateString("en-US", { month: "short", day: "numeric" });
  if (diffYears < 1)
    return date.toLocaleDateString("en-US", { month: "short", day: "numeric" });

  return date.toLocaleDateString("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
};

type MailListItem =
  | { readonly type: "header"; readonly label: string }
  | { readonly type: "email"; readonly email: EmailSummary };

/** `useEmailGrouping`, boundaries included. */
const groupEmails = (
  emails: readonly EmailSummary[],
): readonly MailListItem[] => {
  if (emails.length === 0) return [];

  const today = new Date();
  today.setHours(0, 0, 0, 0);

  const yesterday = new Date(today);
  yesterday.setDate(yesterday.getDate() - 1);

  const lastWeekStart = new Date(today);
  lastWeekStart.setDate(lastWeekStart.getDate() - 7);

  const lastMonthStart = new Date(today);
  lastMonthStart.setDate(lastMonthStart.getDate() - 30);

  const todayEmails: EmailSummary[] = [];
  const yesterdayEmails: EmailSummary[] = [];
  const lastWeekEmails: EmailSummary[] = [];
  const lastMonthEmails: EmailSummary[] = [];
  const olderEmails: EmailSummary[] = [];

  emails.forEach((email) => {
    const emailDate = new Date(email.time);

    if (emailDate >= today) {
      todayEmails.push(email);
    } else if (emailDate >= yesterday) {
      yesterdayEmails.push(email);
    } else if (emailDate >= lastWeekStart) {
      lastWeekEmails.push(email);
    } else if (emailDate >= lastMonthStart) {
      lastMonthEmails.push(email);
    } else {
      olderEmails.push(email);
    }
  });

  const items: MailListItem[] = [];
  const push = (label: string, section: readonly EmailSummary[]) => {
    if (section.length === 0) return;
    items.push({ type: "header", label });
    section.forEach((email) => items.push({ type: "email", email }));
  };

  push("Today", todayEmails);
  push("Yesterday", yesterdayEmails);
  push("Last 7 Days", lastWeekEmails);
  push("Last 30 Days", lastMonthEmails);
  push("Older", olderEmails);

  return items;
};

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
  }),
  message: MailMessage,
  queries: {
    emails: { query: ListEmails, args: () => ({}) },
    analysis: {
      query: ListEmailAnalysis,
      args: ({ queries }) =>
        AsyncResult.isSuccess(queries.emails)
          ? { ids: queries.emails.value.emails.map((email) => email.id) }
          : undefined,
    },
  },
});

export const MailPageNoDeps = MailPageDef.make({
  init: () => ({
    selected: [],
    mobile: viewportNow().mobile,
    height: viewportNow().height,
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
    ViewportChanged: ($, { mobile, height }) => $.evolve({ mobile, height }),
  },

  view: (h, model) =>
    AsyncResult.match(h.queries.emails, {
      onInitial: () =>
        h.div
          .class("flex h-full w-full items-center justify-center")
          .children(MailSpinner(h)),
      onFailure: () => LoadErrorState(h),
      onSuccess: ({ value: page }) => {
        const items = groupEmails(page.emails);
        const itemSize = model.mobile ? 70 : 55;
        // React's `itemCount` adds one loader row whenever the page holds an
        // email, so its scroll height is one row taller than the visible list.
        const rowCount = items.length + (page.emails.length > 0 ? 1 : 0);
        const analysis = new Set(
          AsyncResult.isSuccess(h.queries.analysis)
            ? h.queries.analysis.value
            : [],
        );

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
                  ),
              ),
          );
      },
    }),
});

export const MailPage = MailPageNoDeps.pipe(
  Component.provide([
    ListEmails.layer,
    ListEmailAnalysis.layer,
    ApplyEmailAction.layer,
    ReloadEmails.layer,
  ]),
);
