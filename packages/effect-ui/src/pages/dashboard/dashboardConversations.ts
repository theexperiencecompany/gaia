import type { DashboardH } from "./dashboard.types";
import { DashboardMessage } from "./dashboard.types";
import { BaseCard } from "./dashboardCards";
import type { DashboardConversation } from "./dashboardData";
import { browserTimezone } from "./dashboardData";
import {
  CHIP_CONTENT,
  CHIP_DEFAULT,
  chip,
  discordIcon,
  glyph,
} from "./dashboardUi";

// ---------------------------------------------------------------------------
// Recent conversations
// ---------------------------------------------------------------------------

const ConversationRow = (h: DashboardH, conversation: DashboardConversation) =>
  h.button
    .key(conversation.conversation_id)
    .attr("type", "button")
    .class(
      "flex w-full cursor-pointer items-start gap-3 p-4 text-left transition-colors hover:bg-zinc-700/30",
    )
    .on("click", () => {
      if (typeof window !== "undefined") {
        window.location.assign(
          `/chat/${encodeURIComponent(conversation.conversation_id)}`,
        );
      }
      return DashboardMessage.Opened();
    })
    .children(
      h.div.class("min-w-0 flex-1 flex justify-between").children(
        h.div
          .class("")
          .children(
            h.div
              .class("flex items-start justify-between gap-2")
              .children(
                h.h3
                  .class("text-base font-medium text-white line-clamp-1")
                  .children(conversation.title),
                conversation.starred
                  ? h.span.class("flex-shrink-0 text-yellow-500").children("★")
                  : null,
              ),
            conversation.description !== ""
              ? h.p
                  .class("mt-1 text-xs text-zinc-400 line-clamp-2")
                  .children(conversation.description)
              : null,
          ),
        h.div.class("mt-2 flex items-center gap-1").children(
          chip(
            h,
            CHIP_DEFAULT,
            glyph(h, "MessageMultiple02", "mx-1", 15, 15),
            `${conversation.messageCount} ${
              conversation.messageCount === 1 ? "message" : "messages"
            }`,
          ),
          chip(
            h,
            CHIP_DEFAULT,
            glyph(h, "Calendar03", "mx-1", 15, 15),
            new Date(conversation.updated_at).toLocaleDateString("en-US", {
              timeZone: browserTimezone(),
            }),
          ),
          conversation.is_system_generated
            ? h.div
                .class(CHIP_DEFAULT)
                .children(
                  h.span.class(CHIP_CONTENT).children(discordIcon(h, 13, 13)),
                )
            : null,
        ),
      ),
    );

export const ConversationsCard = (
  h: DashboardH,
  conversations: readonly DashboardConversation[],
  loading: boolean,
) =>
  BaseCard(h, {
    title: "Recent Conversations",
    icon: "MessageMultiple02",
    isFetching: loading,
    isEmpty: conversations.length === 0 && !loading,
    emptyMessage: "No recent conversations",
    hasMenu: true,
    children: h.div
      .class("space-y-0")
      .children(
        conversations
          .slice(0, 20)
          .map((conversation) => ConversationRow(h, conversation)),
      ),
  });
