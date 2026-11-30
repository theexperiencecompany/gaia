import { Command, Component } from "@effect/ui";
import { Effect, Schema } from "effect";
import { Api } from "../../services/Api";
import { EmailAction, OkResponse } from "./mail.types";
import type { EmailPage, EmailSummary } from "./mailData";
import { ListEmails } from "./mailQueries";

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
