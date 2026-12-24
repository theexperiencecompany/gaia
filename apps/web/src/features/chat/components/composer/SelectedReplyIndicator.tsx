"use client";

import { Cancel01Icon, LinkBackwardIcon } from "@icons";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import type React from "react";
import { useEffect, useRef } from "react";
import { Press } from "@/components/card-kit/press";
import { GaiaButton } from "@/components/shared/GaiaButton";
import type { ReplyToMessageData } from "@/stores/composerStore.types";

interface SelectedReplyIndicatorProps {
  replyToMessage: ReplyToMessageData | null;
  onRemove?: () => void;
  onNavigate?: (messageId: string) => void;
  isSlashCommandDropdownOpen?: boolean;
  /** When true, shows a smaller display-only version with connector line (for chat bubbles) */
  isDisplayOnly?: boolean;
  /** When true, hides the connector line in display-only mode */
  hideConnector?: boolean;
}

/**
 * Truncates content to a maximum length with ellipsis.
 */
const truncateContent = (content: string, maxLength = 70): string => {
  if (content.length <= maxLength) return content;
  return `${content.slice(0, maxLength).trim()}...`;
};

/**
 * 90-degree elbow connector line for threaded reply visualization.
 * Goes from right edge of indicator, down to the message below.
 */
const ReplyConnectorLine: React.FC = () => (
  <div className="absolute -right-7 top-12 -translate-y-1/2 scale-200">
    <svg
      width="14"
      height="20"
      viewBox="0 0 14 20"
      fill="none"
      className="text-ink-ghost"
    >
      <title>Reply Connector Line</title>
      <path
        d="M0 3 L5 3 Q11 3 11 9 L11 20"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
        fill="none"
      />
    </svg>
  </div>
);

const SelectedReplyIndicator: React.FC<SelectedReplyIndicatorProps> = ({
  replyToMessage,
  onRemove,
  onNavigate,
  isDisplayOnly = false,
  hideConnector = false,
  isSlashCommandDropdownOpen = false,
}) => {
  const onRemoveRef = useRef(onRemove);
  const isSlashCommandOpenRef = useRef(isSlashCommandDropdownOpen);
  useEffect(() => {
    onRemoveRef.current = onRemove;
    isSlashCommandOpenRef.current = isSlashCommandDropdownOpen;
  });

  // Handle Escape key to close the indicator
  useEffect(() => {
    if (!replyToMessage) return;

    const handleKeyDown = (e: KeyboardEvent) => {
      // defaultPrevented: the dropdown's own Escape closed it on this keypress
      if (
        e.key === "Escape" &&
        !e.defaultPrevented &&
        !isSlashCommandOpenRef.current
      ) {
        e.preventDefault();
        onRemoveRef.current?.();
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [replyToMessage]);

  const handleClick = () => {
    if (replyToMessage && onNavigate) {
      onNavigate(replyToMessage.id);
    }
  };

  // Display-only mode: similar to composer version but slightly smaller, with connector line
  if (isDisplayOnly && replyToMessage) {
    return (
      <div className="relative mr-6">
        <Press
          className="flex w-full cursor-pointer items-center gap-2 rounded-2xl border-line-strong border-2 px-2.5 py-1.5 text-left transition-colors hover:bg-tint max-w-70"
          onPress={handleClick}
        >
          <div className="shrink-0 text-ink-muted">
            <LinkBackwardIcon width={19} height={19} />
          </div>

          <div className="flex flex-col gap-0.5 overflow-hidden">
            <span className="text-xs text-ink-muted font-semibold">
              {replyToMessage.role === "user" ? "You" : "GAIA"}
            </span>
            <span className="truncate text-sm text-ink">
              {truncateContent(replyToMessage.content, 40)}
            </span>
          </div>
        </Press>
        {!hideConnector && <ReplyConnectorLine />}
      </div>
    );
  }

  return (
    <div className="px-2">
      <AnimatePresence>
        {replyToMessage && (
          <m.div
            initial={{ opacity: 0, scale: 0.9, y: 10 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            // exit={{ opacity: 0, scale: 0.9, y: 10 }}
            transition={{
              type: "spring",
              damping: 20,
              stiffness: 300,
            }}
            className="relative flex mt-2 w-full items-center cursor-pointer justify-between rounded-2xl px-3 py-2 hover:bg-control-hover border-dashed border-ink-ghost bg-control border group overflow-hidden"
            onClick={handleClick}
          >
            <div className="flex items-center gap-2">
              <div className="shrink-0 text-ink-muted">
                <LinkBackwardIcon width={18} height={18} />
              </div>

              <div className="flex flex-col gap-0.5 overflow-hidden w-fit">
                <span className="text-xs text-ink-muted font-semibold">
                  {replyToMessage.role === "user" ? "You" : "GAIA"}
                </span>
                <span className="truncate text-sm text-ink w-fit">
                  {truncateContent(replyToMessage.content)}
                </span>
              </div>
            </div>

            <div className="absolute right-2">
              {onRemove && (
                <GaiaButton
                  aria-label="Remove reply"
                  variant="default-solid"
                  shape="pill"
                  type="button"
                  onPress={onRemove}
                  isIconOnly
                  size="sm"
                >
                  <Cancel01Icon width={14} height={14} />
                </GaiaButton>
              )}
            </div>
          </m.div>
        )}
      </AnimatePresence>
    </div>
  );
};

export default SelectedReplyIndicator;
