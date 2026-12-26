/** A chat app on a phone, and what opens it where the user left it: at the chat. */
export interface ChatApp {
  name: string;
  url: string;
}

const CHAT_APPS: Readonly<Record<string, ChatApp | undefined>> = {
  imessage: { name: "Messages", url: "sms://open?message-guid=0" },
  telegram: { name: "Telegram", url: "tg://" },
  whatsapp: { name: "WhatsApp", url: "whatsapp://" },
  slack: { name: "Slack", url: "slack://open" },
  discord: { name: "Discord", url: "discord://" },
};

/** The chat app a link says it was sent in; undefined for none, or one unknown here. */
export const chatAppOf = (
  chat: string | null | undefined,
): ChatApp | undefined => (chat ? CHAT_APPS[chat] : undefined);
