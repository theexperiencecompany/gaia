import { Component, Mount } from "@effect/ui";
import { Html } from "@effect/ui/html";
import { Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { MailMessage, MailReader } from "./mail.types";
import { ApplyEmailAction, ReloadEmails } from "./mailActions";
import { decodeEmailBody, groupEmails } from "./mailData";
import { readerFromUrl, WatchMailScroll } from "./mailMounts";
import {
  GetEmail,
  GetEmailThread,
  ListEmailAnalysis,
  ListEmails,
} from "./mailQueries";
import { findSummary, LoadErrorState, MailReaderView } from "./mailReader";
import { EmailRow, SelectionToolbar } from "./mailRows";
import { MailSpinner, SectionHeader } from "./mailUi";
import type { MailViewport } from "./mailViewport";
import { viewportNow, WatchMailViewport } from "./mailViewport";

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

export { EmailAction, MailMessage, MailReader } from "./mail.types";
export { ApplyEmailAction, ReloadEmails } from "./mailActions";
export {
  InjectMailBody,
  SyncMailUrl,
  WatchMailEscape,
  WatchMailScroll,
} from "./mailMounts";
export {
  GetEmail,
  GetEmailThread,
  ListEmailAnalysis,
  ListEmails,
} from "./mailQueries";
export { WatchMailViewport } from "./mailViewport";
