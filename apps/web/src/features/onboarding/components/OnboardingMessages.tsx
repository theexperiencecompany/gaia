/**
 * Presentational transcript renderer. Given a Q&A `messages` list, paints
 * alternating bot/user chat bubbles. No state, no effects.
 */

import { questionRevealKey } from "@shared/onboarding/state/paceStore";
import type { Message } from "@shared/onboarding/types";
import * as m from "motion/react-m";
import { memo } from "react";
import ChatBubbleUser from "@/features/chat/components/bubbles/user/ChatBubbleUser";
import { USER_BUBBLE_DEFAULTS } from "../constants/bubbleDefaults";
import { EASE_OUT_QUART } from "../constants/motion";
import { OnboardingBotBubbles } from "./OnboardingBotBubbles";

function OnboardingUserBubble({ text }: Readonly<{ text: string }>) {
  return <ChatBubbleUser {...USER_BUBBLE_DEFAULTS} text={text} />;
}

interface OnboardingMessagesProps {
  messages: Message[];
}

function OnboardingMessagesImpl({
  messages,
}: Readonly<OnboardingMessagesProps>) {
  return (
    <>
      {messages.map((message, index) => (
        <m.div
          key={message.id}
          className="mb-4"
          initial={{ opacity: 0, y: 15 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{
            duration: 0.4,
            ease: EASE_OUT_QUART,
            delay: index * 0.05,
          }}
        >
          {message.type === "bot" ? (
            // The current question paces out like someone typing; answered turns
            // are history and render at once. Both go through the same component
            // so answering never remounts (and replays) the bubbles already on screen.
            <OnboardingBotBubbles
              lines={message.lines}
              revealKey={questionRevealKey(message.id)}
              instant={index !== messages.length - 1}
            />
          ) : (
            <div className="flex items-end justify-end gap-0">
              <OnboardingUserBubble text={message.content} />
            </div>
          )}
        </m.div>
      ))}
    </>
  );
}

export const OnboardingMessages = memo(OnboardingMessagesImpl);
