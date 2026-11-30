import { Query } from "@effect/ui";
import { Effect, Option, Schema } from "effect";
import { Api, ApiError } from "../../services/Api";
import {
  BulkSummariesResponse,
  EmailPage,
  EmailSummary,
  GmailMessageResponse,
  GmailMessagesResponse,
  GmailThreadResponse,
  messagesPath,
} from "./mailData";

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
