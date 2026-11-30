import { Mount } from "@effect/ui";
import { AsyncResult } from "effect/reactivity";
import type { ApiError } from "../../services/Api";
import { MailGlyph } from "./icons";
import type { MailH } from "./mail.types";
import { MailMessage, type MailReader } from "./mail.types";
import {
  decodeEmailBody,
  decodeEntities,
  type EmailSummary,
  parseEmail,
} from "./mailData";
import { InjectMailBody, SyncMailUrl, WatchMailEscape } from "./mailMounts";
import {
  BUTTON_FLAT_PRIMARY,
  BUTTON_FLAT_PRIMARY_SM,
  BUTTON_SOLID_PRIMARY,
  MailSpinner,
  RETRY_BUTTON,
} from "./mailUi";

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
      h.div.class("mt-4 flex justify-end").children(
        h.button
          .attr("type", "button")
          .attr("tabindex", "0")
          .attr("data-react-aria-pressable", "true")
          .class(BUTTON_FLAT_PRIMARY_SM)
          .children(
            MailGlyph(h, "ArrowTurnBackward", { size: 14, decorative: true }),
            "Reply",
          ),
      ),
    );

export const findSummary = (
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
export const MailReaderView = (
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
      // vaul promotes the drawer to its own layer; matching will-change keeps
      // the text raster identical to the React drawer.
      .style({
        "--initial-transform": "calc(100% + 8px)",
        willChange: "transform",
      })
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
                .children(MailGlyph(h, "Cancel01", { width: 18, height: 24 })),
            ),
            h.header.class("mb-2 flex items-center gap-2").children(
              h.button
                .attr("type", "button")
                .attr("tabindex", "0")
                .attr("data-react-aria-pressable", "true")
                .class(`${BUTTON_SOLID_PRIMARY} font-medium`)
                .children(
                  MailGlyph(h, "MagicWand05", { decorative: true }),
                  "Get AI Analysis",
                ),
              h.div.class("ml-auto flex gap-2").children(
                h.button
                  .attr("type", "button")
                  .attr("tabindex", "0")
                  .attr("data-react-aria-pressable", "true")
                  .class(BUTTON_FLAT_PRIMARY)
                  .children(
                    MailGlyph(h, "ArrowTurnBackward", {
                      size: 16,
                      decorative: true,
                    }),
                    "Reply",
                  ),
                h.button
                  .attr("type", "button")
                  .attr("tabindex", "0")
                  .attr("data-react-aria-pressable", "true")
                  .class(BUTTON_FLAT_PRIMARY)
                  .children(
                    MailGlyph(h, "ArrowLeftDouble", {
                      size: 16,
                      decorative: true,
                    }),
                    "Reply All",
                  ),
              ),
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

export const LoadErrorState = (h: MailH) =>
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
