"use client";

import { Chip, Tooltip } from "@heroui/react";
import {
  BookOpen01Icon,
  Calendar03Icon,
  ChartLineData01Icon,
  HelpCircleIcon,
  MessageMultiple02Icon,
  PlayIcon,
} from "@icons";
import { toneVariants } from "@shared/cards/tone";
import { FIXED_LOCALE, formatDate } from "@shared/utils";
import { useRouter } from "next/navigation";
import { memo, useCallback, useMemo } from "react";
import { Press } from "@/components/card-kit/press";
import { DiscordIcon } from "@/components/shared/icons";
import { shapeVariants } from "@/components/shared/shape";
import type { CardAction } from "@/features/chat/components/interface/BaseCardView";
import BaseCardView from "@/features/chat/components/interface/BaseCardView";
import { useConversationList } from "@/features/chat/hooks/useConversationList";
import { useSyncStatus } from "@/hooks/useBackgroundSync";
import { getBrowserTimezone } from "@/lib/timezone";
import { useAppendToInput } from "@/stores/composerStore";

const RecentConversationsView = memo(() => {
  const router = useRouter();
  const appendToInput = useAppendToInput();
  const { conversations } = useConversationList();
  const { initialSyncCompleted, syncError } = useSyncStatus();

  // Only show loading when no cache AND initial sync hasn't completed
  const isLoading = conversations.length === 0 && !initialSyncCompleted;

  const displayConversations = useMemo(() => {
    return conversations.slice(0, 20);
  }, [conversations]);

  const handleConversationClick = useCallback(
    (conversationId: string) => {
      router.push(`/c/${conversationId}`);
    },
    [router],
  );

  const actions: CardAction[] = useMemo(
    () => [
      {
        key: "catch-me-up",
        icon: <BookOpen01Icon className="size-4 text-ink-muted" />,
        label: "Catch me up",
        description:
          "Summarise key decisions and open questions from recent chats",
        onPress: () =>
          appendToInput(
            "Summarise my recent GAIA conversations. For each one, tell me the key decisions made, conclusions reached, and any open questions or unresolved items I should be aware of.",
          ),
      },
      {
        key: "unresolved",
        icon: <HelpCircleIcon className="size-4 text-ink-muted" />,
        label: "Find unresolved threads",
        description: "Identify conversations that ended with open action items",
        onPress: () =>
          appendToInput(
            "Go through my recent conversations and identify any that ended without a clear resolution: things where there were open action items, unanswered questions, or follow-ups I still need to do.",
          ),
      },
      {
        key: "themes",
        icon: <ChartLineData01Icon className="size-4 text-ink-muted" />,
        label: "What have we been working on?",
        description:
          "Identify recurring topics and patterns across recent chats",
        onPress: () =>
          appendToInput(
            "Look across my recent GAIA conversations and identify the main themes, recurring topics, and patterns. What have I been spending most of my time thinking about and working on?",
          ),
      },
      {
        key: "continue",
        icon: <PlayIcon className="size-4 text-ink-muted" />,
        label: "Continue where we left off",
        description: "Resume the most recent unfinished conversation",
        onPress: () =>
          appendToInput(
            "Look at my most recent GAIA conversation that had an unresolved question or unfinished task, give me a quick recap of where we were, and let's pick up from there.",
          ),
      },
    ],
    [appendToInput],
  );

  return (
    <BaseCardView
      title="Recent Conversations"
      icon={<MessageMultiple02Icon className="h-6 w-6 text-ink-faint" />}
      isFetching={isLoading}
      isEmpty={displayConversations.length === 0 && !isLoading}
      emptyMessage="No recent conversations"
      errorMessage={syncError ?? undefined}
      path="/chat"
      actions={actions}
    >
      <div className="space-y-0">
        {displayConversations.map((conversation) => (
          <Press
            key={conversation.conversation_id}
            onPress={() =>
              handleConversationClick(conversation.conversation_id)
            }
            className="flex w-full cursor-pointer items-start gap-3 p-4 text-left transition-colors hover:bg-tint"
          >
            <div className="min-w-0 flex-1 flex justify-between">
              <div>
                <div className="flex items-start justify-between gap-2">
                  <h3 className="text-base font-semibold text-ink-strong line-clamp-1">
                    {conversation.title}
                  </h3>
                  {conversation.starred && (
                    <span className="flex-shrink-0 text-warning">★</span>
                  )}
                </div>
                {conversation.description && (
                  <p className="mt-1 text-xs text-ink-muted line-clamp-2">
                    {conversation.description}
                  </p>
                )}
              </div>
              <div className="mt-2 flex items-center gap-1">
                <Chip
                  size="sm"
                  variant="soft"
                  className={shapeVariants({
                    shape: "sm",
                    className: toneVariants({ tone: "muted" }),
                  })}
                >
                  <MessageMultiple02Icon
                    width={15}
                    height={15}
                    className="mx-1"
                  />
                  <Chip.Label>
                    {conversation.messageCount}{" "}
                    {conversation.messageCount === 1 ? "message" : "messages"}
                  </Chip.Label>
                </Chip>

                <Chip
                  size="sm"
                  variant="soft"
                  className={shapeVariants({
                    shape: "sm",
                    className: toneVariants({ tone: "muted" }),
                  })}
                >
                  <Calendar03Icon width={15} height={15} className="mx-1" />
                  <Chip.Label>
                    {formatDate(conversation.updated_at, "numeric", {
                      locale: FIXED_LOCALE,
                      timeZone: getBrowserTimezone(),
                    })}
                  </Chip.Label>
                </Chip>

                {conversation.is_system_generated && (
                  <Tooltip delay={0} closeDelay={0}>
                    <Tooltip.Trigger>
                      <Chip
                        size="sm"
                        variant="soft"
                        className={shapeVariants({
                          shape: "sm",
                          className: toneVariants({ tone: "muted" }),
                        })}
                      >
                        <DiscordIcon
                          width={13}
                          height={13}
                          color="var(--color-discord)"
                        />
                      </Chip>
                    </Tooltip.Trigger>
                    <Tooltip.Content placement="top" showArrow>
                      Auto-generated by GAIA
                    </Tooltip.Content>
                  </Tooltip>
                )}
              </div>
            </div>
          </Press>
        ))}
      </div>
    </BaseCardView>
  );
});

RecentConversationsView.displayName = "RecentConversationsView";

export default RecentConversationsView;
