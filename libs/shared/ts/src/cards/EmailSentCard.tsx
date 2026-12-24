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
    <Box className="w-full min-w-fit max-w-xs rounded-2xl bg-success-soft p-4 text-ink-strong">
      {/* Header */}
      <Box className="mb-3 flex items-center justify-between">
        <Box className="flex items-center gap-2">
          <Gmail width={20} height={20} />
          <CheckmarkCircle02Icon className="h-5 w-5 text-success" />
          <Text className="text-sm font-medium text-success">Email Sent</Text>
        </Box>
        <Chip size="sm" variant="soft" color="success" className="text-xs">
          {formatTime(receipt?.timestamp)}
        </Chip>
      </Box>

      {/* Email Details */}
      <Box className="space-y-2">
        {emailSentData.subject && (
          <Paragraph className="text-sm">
            <Text className="text-ink-muted">Subject: </Text>
            <Text className="text-ink">{emailSentData.subject}</Text>
          </Paragraph>
        )}

        {recipients && recipients.length > 0 && (
          <Paragraph className="text-sm">
            <Text className="text-ink-muted">To: </Text>
            <Text className="text-ink">
              {typeof recipients === "string"
                ? recipients
                : recipients.join(", ")}
            </Text>
          </Paragraph>
        )}

        <Box className="text-sm font-medium text-success">
          {receipt?.message}
        </Box>
      </Box>
    </Box>
  );
}
