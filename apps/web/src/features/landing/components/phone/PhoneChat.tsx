"use client";

import type { MascotActivity } from "@shared/mascot/state";
import type { ReactNode } from "react";
import { Discord } from "@/features/landing/components/phone/chats/Discord";
import { IMessage } from "@/features/landing/components/phone/chats/IMessage";
import { Slack } from "@/features/landing/components/phone/chats/Slack";
import { Telegram } from "@/features/landing/components/phone/chats/Telegram";
import { WhatsApp } from "@/features/landing/components/phone/chats/WhatsApp";
import type {
  ChatPlatform,
  ChatScreenProps,
  PhoneMessage,
} from "@/features/landing/components/phone/messages.types";
import { useMessageAges } from "@/features/landing/components/phone/motion";
import { Phone } from "@/features/landing/components/phone/Phone";

const SCREENS: Record<
  ChatPlatform,
  (props: Readonly<ChatScreenProps>) => ReactNode
> = {
  imessage: IMessage,
  whatsapp: WhatsApp,
  telegram: Telegram,
  slack: Slack,
  discord: Discord,
};

/** The apps that are dark, as they are on the phones we copied them from. */
const DARK: readonly ChatPlatform[] = ["slack", "discord"];

interface PhoneChatProps {
  app: ChatPlatform;
  label: string;
  messages: readonly PhoneMessage[];
  /** What GAIA acts out in its photo. */
  activity: MascotActivity;
  /** Whether time passes in it. */
  isPlaying: boolean;
}

/** A chat with GAIA on an iPhone, in whichever app you already have. */
export function PhoneChat({
  app,
  label,
  messages,
  activity,
  isPlaying,
}: Readonly<PhoneChatProps>) {
  const { timed, frame } = useMessageAges(messages, isPlaying);
  const Screen = SCREENS[app];
  return (
    <Phone
      label={label}
      systemColor={DARK.includes(app) ? "#FFFFFF" : undefined}
    >
      <div
        key={app}
        className="h-full animate-in transition-none duration-200 fade-in motion-reduce:animate-none"
      >
        <Screen messages={timed} frame={frame} activity={activity} />
      </div>
    </Phone>
  );
}
