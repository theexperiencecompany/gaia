import { Box, Hint, Press, ScrollShadow, Text } from "@card-kit";
import { useAppendToInput } from "@card-kit/app";
import { type ReactNode, useEffect, useState } from "react";
import type { EmailFetchData } from "../chat";
import { FIXED_LOCALE, formatInboxTime, YESTERDAY } from "../utils/dateUtils";
import { Gmail } from "./brand-icons";
import { CollapsibleList } from "./CollapsibleList";

interface EmailListProps {
  emails?: EmailFetchData[] | null;
  backgroundColor?: string;
  maxHeight?: string;
  isCollapsible?: boolean;
  /** Follows the last row inside the scroller. */
  footer?: ReactNode;
}

function extractSenderName(from: string): string {
  // Extract name before email or use email if no name
  const match = from.match(/^"?([^"<]+)"?\s*</);
  if (match) {
    return match[1].trim();
  }

  // If no angle brackets, check for name before space
  const spaceMatch = from.match(/^([^<]+)\s+</);
  if (spaceMatch) {
    return spaceMatch[1].trim();
  }

  // Extract just the email part if no name
  const emailMatch = from.match(/<([^>]+)>/);
  if (emailMatch) {
    return emailMatch[1].split("@")[0];
  }

  return from.split("@")[0] || from;
}

function formatTime(time: string | null): string {
  return time ? formatInboxTime(time, new Date(), FIXED_LOCALE) : YESTERDAY;
}

/**
 * Relative time label for one email row. Locale-dependent formatting runs
 * after mount so the server-rendered markup matches (no hydration mismatch).
 */
function EmailTime({ time }: Readonly<{ time: string | null }>) {
  const [label, setLabel] = useState("");

  useEffect(() => {
    setLabel(formatTime(time));
  }, [time]);

  return <Text className="text-xs text-gray-400">{label}</Text>;
}

export function EmailListCard({
  emails,
  backgroundColor = "bg-zinc-800",
  maxHeight = "max-h-[300px]",
  isCollapsible = true,
  footer,
}: Readonly<EmailListProps>) {
  const appendToInput = useAppendToInput();

  const handleEmailClick = (email: EmailFetchData) => {
    if (email.thread_id) {
      const sender = extractSenderName(email.from);
      appendToInput(
        `Tell me about the mail with thread id: ${email.thread_id} from ${sender} with subject "${email.subject}"`,
      );
    }
  };

  if (emails) {
    const isSingle = emails.length === 1;
    const content = (
      <Box
        className={`w-full max-w-2xl ${backgroundColor} px-3 text-white ${
          isSingle ? "rounded-2xl py-1" : "rounded-3xl py-3"
        }`}
      >
        {/* Email List */}
        <ScrollShadow className={`${maxHeight} divide-y divide-zinc-800`}>
          {!!emails &&
            emails.length > 0 &&
            emails.map((email) => (
              <Hint
                key={email.id}
                text={`Ask about this email from ${extractSenderName(email.from || "Unknown Sender")}`}
              >
                <Press
                  className="group flex w-full cursor-pointer items-center gap-3 p-3 text-left sm:gap-4 transition-colors hover:bg-zinc-700"
                  onPress={() => handleEmailClick(email)}
                >
                  <Box className="w-20 flex-shrink-0 sm:w-40">
                    <Text className="block truncate text-sm font-medium text-gray-300">
                      {extractSenderName(email.from || "Unknown Sender")}
                    </Text>
                  </Box>

                  <Box className="min-w-0 flex-1">
                    <Text className="block truncate text-sm text-white group-hover:text-gray-100">
                      {email.subject || "Unknown Subject"}
                    </Text>
                  </Box>

                  {/* Time */}
                  <Box className="w-14 flex-shrink-0 text-right sm:w-20">
                    <EmailTime time={email.time || null} />
                  </Box>
                </Press>
              </Hint>
            ))}

          {footer}
        </ScrollShadow>
      </Box>
    );

    return (
      <CollapsibleList
        icon={<Gmail width={20} height={20} />}
        count={emails.length}
        label="Email"
        isCollapsible={isCollapsible}
      >
        {content}
      </CollapsibleList>
    );
  }

  return null;
}
