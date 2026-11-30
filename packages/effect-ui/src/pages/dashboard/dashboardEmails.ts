import type { DashboardH } from "./dashboard.types";
import { BaseCard } from "./dashboardCards";
import {
  CONNECT_ACTION_LABEL,
  emailTime,
  extractSenderName,
  type integrationState,
} from "./dashboardData";
import { spinnerMd } from "./dashboardUi";

// ---------------------------------------------------------------------------
// Unread emails
// ---------------------------------------------------------------------------

interface EmailRow {
  readonly id: string;
  readonly from: string;
  readonly subject: string;
  readonly time: string;
  readonly threadId?: string | undefined;
}

export const UnreadEmailsCard = (
  h: DashboardH,
  emails: readonly EmailRow[],
  state: ReturnType<typeof integrationState>,
  isFetching: boolean,
) => {
  const isConnected = state === "connected";
  const connectLabel = CONNECT_ACTION_LABEL[state];

  const formatted = emails
    .map((email) => ({
      from: email.from || "",
      subject: email.subject || "No Subject",
      time: email.time || "",
      thread_id: email.threadId,
      id: email.id,
    }))
    .sort((a, b) => {
      const timeA = new Date(a.time || 0).getTime();
      const timeB = new Date(b.time || 0).getTime();
      return timeB - timeA;
    });

  const isEmpty = !isFetching && formatted.length === 0;
  const single = formatted.length === 1;

  return BaseCard(h, {
    title: "Unread emails",
    icon: "InboxUnread",
    isFetching,
    isEmpty,
    emptyMessage: "No unread emails",
    isConnected,
    connect: {
      icon: "gmail",
      title: `${connectLabel} Your Gmail`,
      description: "Access and manage your emails",
      button: connectLabel,
    },
    hasMenu: true,
    children: isFetching
      ? h.div
          .class("flex h-full items-center justify-center")
          .children(spinnerMd(h))
      : h.div.class("w-full").children(
          h.div
            .class(
              `w-full max-w-2xl bg-secondary-bg px-3 text-white ${
                single ? "rounded-2xl py-1" : "rounded-3xl py-3"
              }`,
            )
            .children(
              h.div.class("overflow-y-auto divide-y divide-zinc-800").children(
                formatted.map((email) =>
                  h.button
                    .key(email.id)
                    .attr("type", "button")
                    .class(
                      "group flex w-full cursor-pointer items-center gap-4 p-3 text-left transition-colors hover:bg-zinc-700",
                    )
                    .children(
                      h.div
                        .class("w-40 flex-shrink-0")
                        .children(
                          h.span
                            .class(
                              "block truncate text-sm font-medium text-gray-300",
                            )
                            .children(
                              extractSenderName(email.from || "Unknown Sender"),
                            ),
                        ),
                      h.div
                        .class("min-w-0 flex-1")
                        .children(
                          h.span
                            .class(
                              "block truncate text-sm text-white group-hover:text-gray-100",
                            )
                            .children(email.subject || "Unknown Subject"),
                        ),
                      h.div
                        .class("w-20 flex-shrink-0 text-right")
                        .children(
                          h.span
                            .class("text-xs text-gray-400")
                            .children(emailTime(email.time || "")),
                        ),
                    ),
                ),
              ),
            ),
        ),
  });
};
