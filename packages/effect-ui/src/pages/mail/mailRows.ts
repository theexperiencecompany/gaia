import { MailGlyph } from "./icons";
import type { MailH } from "./mail.types";
import { MailMessage } from "./mail.types";
import { type EmailSummary, parseEmail } from "./mailData";
import {
  CLEAR_SELECTION_BUTTON,
  TimeCell,
  TOOLBAR_DANGER,
  TOOLBAR_DEFAULT,
  TOOLBAR_WARNING,
} from "./mailUi";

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
        .children(MailGlyph(h, "Delete02", { size: 19 })),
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

export const EmailRow = (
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

export const SelectionToolbar = (h: MailH, selected: readonly string[]) =>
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
