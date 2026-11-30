import { UiSchema } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";

export const OkResponse = Schema.Unknown;

export const EmailAction = Schema.Literals([
  "read",
  "unread",
  "star",
  "unstar",
  "archive",
  "trash",
]);

export type EmailAction = typeof EmailAction.Type;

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

export type MailH = H<typeof MailMessage.Type>;
