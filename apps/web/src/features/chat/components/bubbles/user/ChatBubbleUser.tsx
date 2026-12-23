import Image from "next/image";

import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { PastWorkflowCard } from "@/features/chat/components/bubbles/PastWorkflowCard";
import SelectedCalendarEventIndicator from "@/features/chat/components/composer/SelectedCalendarEventIndicator";
import SelectedReplyIndicator from "@/features/chat/components/composer/SelectedReplyIndicator";
import SelectedToolIndicator from "@/features/chat/components/composer/SelectedToolIndicator";
import MarkdownRenderer from "@/features/chat/components/interface/MarkdownRenderer";
import { useChatBubbleUser } from "@/features/chat/hooks/useChatBubbleUser";
import { cn } from "@/lib/utils";
import type {
  BubbleGrouping,
  ChatBubbleUserProps,
} from "@/types/features/chatBubbleTypes";
import type { AttachedFileData } from "@/types/shared/fileTypes";

import { MessageReactions } from "../MessageReactions";
import ChatBubbleFilePreview from "./ChatBubbleFilePreview";
import { ChatBubbleUserFooter } from "./ChatBubbleUserFooter";
import { TodoRunWakeIndicator } from "./TodoRunWakeIndicator";

const DEFAULT_FILE_DATA: AttachedFileData[] = [];

function scrollToMessage(messageId: string) {
  const messageElement = document.getElementById(messageId);
  if (!messageElement) return;
  messageElement.scrollIntoView({ behavior: "smooth", block: "center" });
  messageElement.style.transition = "scale 0.3s ease";
  messageElement.style.scale = "1.02";
  setTimeout(() => {
    messageElement.style.scale = "1";
  }, 300);
}

type BubbleIndicatorsProps = Pick<
  ChatBubbleUserProps,
  | "selectedTool"
  | "toolCategory"
  | "selectedWorkflow"
  | "selectedCalendarEvent"
  | "todo_run_wake"
  | "replyToMessage"
> & { fileData: AttachedFileData[] };

function BubbleIndicators({
  fileData,
  selectedTool,
  toolCategory,
  selectedWorkflow,
  selectedCalendarEvent,
  todo_run_wake,
  replyToMessage,
}: BubbleIndicatorsProps) {
  return (
    <>
      {fileData.length > 0 && <ChatBubbleFilePreview files={fileData} />}

      {selectedTool && (
        <div className="flex justify-end top-1.5 relative">
          <SelectedToolIndicator
            toolName={selectedTool}
            toolCategory={toolCategory}
          />
        </div>
      )}

      {selectedWorkflow && (
        <div className="flex justify-end">
          <PastWorkflowCard
            title={selectedWorkflow.title}
            description={selectedWorkflow.description}
          />
        </div>
      )}

      {selectedCalendarEvent && (
        <div className="flex justify-end">
          <SelectedCalendarEventIndicator event={selectedCalendarEvent} />
        </div>
      )}

      {todo_run_wake && (
        <div className="flex justify-end">
          <TodoRunWakeIndicator wake={todo_run_wake} />
        </div>
      )}

      {replyToMessage && (
        <div className="flex justify-end">
          <SelectedReplyIndicator
            replyToMessage={replyToMessage}
            isDisplayOnly={true}
            onNavigate={scrollToMessage}
          />
        </div>
      )}
    </>
  );
}

export default function ChatBubbleUser({
  text,
  date,
  message_id,
  fileData = DEFAULT_FILE_DATA,
  selectedTool,
  toolCategory,
  selectedWorkflow,
  selectedCalendarEvent,
  todo_run_wake,
  replyToMessage,
  queued,
  failed,
  reaction,
  disableActions = false,
  onRetry,
  isRetrying,
  loading,
  hideAvatar = false,
  fullWidth = false,
  grouping,
}: ChatBubbleUserProps & {
  disableActions?: boolean;
  hideAvatar?: boolean;
  fullWidth?: boolean;
  grouping?: BubbleGrouping;
}) {
  const isGroupedWithNext = grouping?.withNext ?? false;
  const isGroupedWithPrev = grouping?.withPrev ?? false;
  const { hasContent, user, isEmojiOnly, bubbleClassName, textClassName } =
    useChatBubbleUser({
      text,
      fileData,
      selectedTool,
      selectedWorkflow,
      selectedCalendarEvent,
      todoRunWake: todo_run_wake,
      fullWidth,
    });

  if (!hasContent) return null;

  // A queued or failed message keeps its footer: its label and Retry must stay reachable.
  const showFooter = !isGroupedWithNext || queued || failed;

  return (
    <div
      className={cn(
        "group flex w-full justify-end gap-3",
        isGroupedWithPrev && "mt-1.5",
      )}
      style={{ contentVisibility: "auto", containIntrinsicSize: "0 80px" }}
    >
      <div className="flex flex-col items-end gap-1">
        {/* Bubble content + avatar aligned at bottom */}
        <div className="flex items-end gap-1" id={message_id}>
          <div
            className={`chat_bubble_container user transition-opacity duration-300 ${
              queued ? "opacity-50" : "opacity-100"
            } ${reaction ? "mt-7" : ""}`}
          >
            <BubbleIndicators
              fileData={fileData}
              selectedTool={selectedTool}
              toolCategory={toolCategory}
              selectedWorkflow={selectedWorkflow}
              selectedCalendarEvent={selectedCalendarEvent}
              todo_run_wake={todo_run_wake}
              replyToMessage={replyToMessage}
            />

            {text?.trim() && (
              <div
                className={cn(
                  "relative",
                  bubbleClassName,
                  isGroupedWithNext && "imessage-grouped-first",
                )}
              >
                {reaction && <MessageReactions reaction={reaction} />}
                {isEmojiOnly ? (
                  <div className={textClassName}>{text}</div>
                ) : (
                  <div className="max-w-[30vw] select-text text-[15px]">
                    <MarkdownRenderer
                      content={text}
                      isStreaming={loading}
                      lightBackground
                    />
                  </div>
                )}
              </div>
            )}
          </div>

          {!hideAvatar && (
            <div className="min-w-10">
              {!isGroupedWithNext && (
                <Avatar className="rounded-full bg-black">
                  <AvatarImage
                    src={user?.picture ?? undefined}
                    alt="User Avatar"
                  />
                  <AvatarFallback>
                    <Image
                      src={"/images/avatars/default.webp"}
                      width={35}
                      height={35}
                      alt="Default profile picture"
                    />
                  </AvatarFallback>
                </Avatar>
              )}
            </div>
          )}
        </div>

        {showFooter && (
          <ChatBubbleUserFooter
            text={text}
            date={date}
            message_id={message_id}
            queued={queued}
            failed={failed}
            onRetry={onRetry}
            isRetrying={isRetrying}
            disableActions={disableActions}
            hideAvatar={hideAvatar}
          />
        )}
      </div>
    </div>
  );
}
