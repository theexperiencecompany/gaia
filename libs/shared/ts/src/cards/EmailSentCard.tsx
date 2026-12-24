import { Box, Chip, Paragraph, Text } from "@card-kit";
import { CheckmarkCircle02Icon } from "@icons";
import type { EmailSentData } from "../chat";
import {
  FIXED_LOCALE,
  formatRelativeDate,
  formatTime as formatTimeOfDay,
} from "../utils/dateUtils";
import { Gmail } from "./brand-icons";

interface EmailSentCardProps {
  emailSentData: EmailSentData;
}

const SECONDS_PER_HOUR = 3600;

const formatClockOf = (timestamp: string) =>
  formatTimeOfDay(timestamp, { locale: FIXED_LOCALE });

const formatTime = (timestamp: string | null | undefined) => {
  if (!timestamp) return "Just now";
  const secondsAgo = (Date.now() - new Date(timestamp).getTime()) / 1000;
  return secondsAgo < SECONDS_PER_HOUR
    ? formatRelativeDate(timestamp, { locale: FIXED_LOCALE })
    : formatClockOf(timestamp);
};

export function EmailSentCard({ emailSentData }: Readonly<EmailSentCardProps>) {
  // Only a sent stored draft carries the send receipt; a sent compose card has just its fields.
  const receipt = "message" in emailSentData ? emailSentData : undefined;
  const recipients = receipt?.recipients;
  return (
    <Box className="w-full min-w-fit max-w-xs rounded-2xl bg-green-900/20 p-4 text-white">
      {/* Header */}
      <Box className="mb-3 flex items-center justify-between">
        <Box className="flex items-center gap-2">
          <Gmail width={20} height={20} />
          <CheckmarkCircle02Icon className="h-5 w-5 text-green-400" />
          <Text className="text-sm font-medium text-green-400">Email Sent</Text>
        </Box>
        <Chip size="sm" variant="soft" color="success" className="text-xs">
          {formatTime(receipt?.timestamp)}
        </Chip>
      </Box>

      {/* Email Details */}
      <Box className="space-y-2">
        {emailSentData.subject && (
          <Paragraph className="text-sm">
            <Text className="text-gray-400">Subject: </Text>
            <Text className="text-gray-200">{emailSentData.subject}</Text>
          </Paragraph>
        )}

        {recipients && recipients.length > 0 && (
          <Paragraph className="text-sm">
            <Text className="text-gray-400">To: </Text>
            <Text className="text-gray-200">
              {typeof recipients === "string"
                ? recipients
                : recipients.join(", ")}
            </Text>
          </Paragraph>
        )}

        <Box className="text-sm font-medium text-green-400">
          {receipt?.message}
        </Box>
      </Box>
    </Box>
  );
}
