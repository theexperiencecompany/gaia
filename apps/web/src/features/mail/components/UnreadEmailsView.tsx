"use client";

import { Spinner } from "@heroui/react";
import {
  BookOpen01Icon,
  CheckListIcon,
  CheckmarkCircle02Icon,
  Clock01Icon,
  Edit02Icon,
  InboxUnreadIcon,
  Notification01Icon,
} from "@icons";
import { Gmail } from "@shared/cards/brand-icons";
import { EmailListCard } from "@shared/cards/EmailListCard";
import type React from "react";
import { useEffect, useMemo, useRef } from "react";
import type { CardAction } from "@/features/chat/components/interface/BaseCardView";
import BaseCardView from "@/features/chat/components/interface/BaseCardView";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";
import { useAppendToInput } from "@/stores/composerStore";
import type { EmailData, EmailFetchData } from "@/types/features/mailTypes";

/** Connection + fetch status of the Gmail inbox backing the card. */
interface UnreadEmailsStatus {
  isConnected?: boolean;
  /** Connect/Reconnect/Retry — the verb that matches Gmail's current status. */
  connectLabel?: string;
  isFetching?: boolean;
  hasNextPage?: boolean;
  isFetchingNextPage?: boolean;
}

interface UnreadEmailsViewProps {
  emails?: EmailData[];
  status?: UnreadEmailsStatus;
  onConnect?: (integrationId: string) => void;
  onLoadMore?: () => void;
}

type MoreEmailsProps = Pick<UnreadEmailsViewProps, "onLoadMore"> &
  Pick<UnreadEmailsStatus, "hasNextPage" | "isFetchingNextPage">;

/** Asks for the next page as the end of the list comes near. */
function MoreEmails({
  onLoadMore,
  hasNextPage,
  isFetchingNextPage,
}: MoreEmailsProps) {
  const sentinelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const sentinel = sentinelRef.current;
    if (!sentinel || !onLoadMore || !hasNextPage) return;

    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0].isIntersecting && !isFetchingNextPage) onLoadMore();
      },
      { rootMargin: "300px", threshold: 0 },
    );
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [onLoadMore, hasNextPage, isFetchingNextPage]);

  return (
    <>
      {hasNextPage && <div ref={sentinelRef} className="h-1" />}
      {isFetchingNextPage && (
        <div className="flex items-center justify-center py-2">
          <Spinner size="sm" color="current" />
        </div>
      )}
    </>
  );
}

const UnreadEmailsView: React.FC<UnreadEmailsViewProps> = ({
  emails = [],
  status = {},
  onConnect,
  onLoadMore,
}) => {
  // Destructured here rather than inline: TypeScript 7.1 stops contextually
  // typing an empty object literal used as a nested destructuring default,
  // which turned every field into an implicit `any` (TS7031).
  const {
    isConnected = true,
    connectLabel = "Connect",
    isFetching = false,
    hasNextPage,
    isFetchingNextPage,
  } = status;

  const appendToInput = useAppendToInput();

  // Convert EmailData to EmailFetchData format expected by EmailListCard
  // and sort by time (most recent first)
  const formattedEmails: EmailFetchData[] =
    emails
      ?.map((email: EmailData) => ({
        from: email.from || "",
        subject: email.subject || "No Subject",
        time: email.time || "",
        thread_id: email.threadId,
        id: email.id,
      }))
      .sort((a, b) => {
        const timeA = new Date(a.time || 0).getTime();
        const timeB = new Date(b.time || 0).getTime();
        return timeB - timeA; // Most recent first
      }) || [];

  const isEmpty =
    !isFetching && (!formattedEmails || formattedEmails.length === 0);

  const actions: CardAction[] = useMemo(
    () => [
      {
        key: "triage",
        label: "Triage my inbox",
        description: "Rank emails by urgency and flag what needs a reply today",
        icon: <CheckListIcon className="size-4 text-ink-muted" />,
        onPress: () =>
          appendToInput(
            "Please triage my unread emails. Rank them by urgency, identify which ones need a reply today, which can wait, and which I can ignore entirely.",
          ),
      },
      {
        key: "draft-replies",
        label: "Draft pending replies",
        description: "Generate draft replies for emails awaiting a response",
        icon: <Edit02Icon className="size-4 text-ink-muted" />,
        onPress: () =>
          appendToInput(
            "Look through my unread emails and identify all the ones where someone is waiting for a reply from me. Then draft a reply for each one.",
          ),
      },
      {
        key: "action-items",
        label: "Extract action items",
        description: "Create todos from commitments buried in emails",
        icon: <CheckmarkCircle02Icon className="size-4 text-ink-muted" />,
        onPress: () =>
          appendToInput(
            "Scan my unread emails and extract every action item, commitment, or task someone is waiting on me for. Create todos for each one.",
          ),
      },
      {
        key: "summarise-threads",
        label: "Summarise threads",
        description: "Collapse long email chains into 2-line catch-ups",
        icon: <BookOpen01Icon className="size-4 text-ink-muted" />,
        onPress: () =>
          appendToInput(
            "Summarise each of my unread email threads in 1 to 2 sentences so I can quickly understand what's going on without reading every message.",
          ),
      },
      {
        key: "follow-ups",
        label: "Chase no-replies",
        description: "Find sent emails with no response and draft follow-ups",
        icon: <Clock01Icon className="size-4 text-ink-muted" />,
        onPress: () =>
          appendToInput(
            "Find emails I sent more than 3 days ago that haven't received a reply yet, and draft a polite follow-up for each one.",
          ),
      },
      {
        key: "unsubscribe",
        label: "Unsubscribe audit",
        description:
          "List newsletters I haven't opened recently and offer to remove them",
        icon: <Notification01Icon className="size-4 text-ink-muted" />,
        onPress: () =>
          appendToInput(
            "Look through my inbox and identify newsletters or marketing emails I haven't opened in the past 30 days. List them and ask me which ones I'd like to unsubscribe from.",
          ),
      },
    ],
    [appendToInput],
  );

  return (
    <BaseCardView
      title="Unread emails"
      icon={<InboxUnreadIcon className="h-6 w-6 text-ink-faint" />}
      isFetching={isFetching}
      isEmpty={isEmpty}
      emptyMessage="No unread emails"
      errorMessage="Failed to load unread emails"
      isConnected={isConnected}
      connectIntegrationId="gmail"
      onConnect={onConnect}
      connectButtonText={connectLabel}
      connectTitle={`${connectLabel} Your Gmail`}
      connectDescription="Access and manage your emails"
      connectIcon={<Gmail width={32} height={32} />}
      actions={actions}
    >
      {isFetching ? (
        <div className="flex h-full items-center justify-center">
          <MascotSpinner size="inline" />
        </div>
      ) : (
        <EmailListCard
          emails={formattedEmails}
          backgroundColor="bg-sidebar"
          maxHeight=""
          isCollapsible={false}
          footer={
            <MoreEmails
              onLoadMore={onLoadMore}
              hasNextPage={hasNextPage}
              isFetchingNextPage={isFetchingNextPage}
            />
          }
        />
      )}
    </BaseCardView>
  );
};

export default UnreadEmailsView;
