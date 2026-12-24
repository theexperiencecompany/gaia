import {
  Accordion,
  accordionVariants,
  Box,
  Chip,
  EmailBody,
  ScrollShadow,
  shapeVariants,
  Text,
} from "@card-kit";
import type { EmailThreadItem } from "../api/generated";
import type { EmailThreadData } from "../chat";
import { FIXED_LOCALE, formatInboxTime, YESTERDAY } from "../utils/dateUtils";
import { Gmail } from "./brand-icons";
import { parseEmail } from "./parseEmail";

const accordionStyles = accordionVariants({ variant: "light" });

// Use the same formatTime function as EmailListCard
function formatTime(time: string | null): string {
  return time ? formatInboxTime(time, new Date(), FIXED_LOCALE) : YESTERDAY;
}

function EmailBodyRenderer({
  body,
  content: messageContent,
}: Readonly<{
  body: string;
  content: EmailThreadItem["content"];
}>) {
  // A plain-string content carries no html/text parts; the body renders instead.
  const content =
    typeof messageContent === "string" ? undefined : messageContent;
  const htmlContent = content?.html || content?.text || body;

  if (!body && (!content || (!content.text && !content.html))) {
    return (
      <Box className="p-4 text-sm text-gray-500">No content available.</Box>
    );
  }

  return (
    <Box className="relative w-full overflow-auto shadow-md">
      <EmailBody html={htmlContent} isPaper />
    </Box>
  );
}

export function EmailThreadCard({
  emailThreadData,
}: Readonly<{
  emailThreadData: EmailThreadData;
}>) {
  return (
    <Box
      className={`mx-auto w-full rounded-2xl bg-zinc-800 p-3 py-0 text-white transition-colors duration-300`}
    >
      <Accordion
        className={accordionStyles.base()}
        defaultExpandedKeys={["email-thread"]}
      >
        <Accordion.Item id="email-thread">
          <Accordion.Heading>
            <Accordion.Trigger className={accordionStyles.trigger()}>
              <Box className="flex items-center gap-3">
                <Gmail width={22} height={22} />
                <Box className="flex flex-col">
                  <Text className="text-sm font-medium">
                    Fetched Email Thread
                  </Text>
                </Box>
              </Box>
              <Accordion.Indicator className={accordionStyles.indicator()} />
            </Accordion.Trigger>
          </Accordion.Heading>
          <Accordion.Panel>
            <Box className={accordionStyles.content()}>
              <ScrollShadow className="max-h-[50vh]">
                <Box className="space-y-3">
                  {emailThreadData.messages.map((message) => {
                    const { name: senderName, email: senderEmail } = parseEmail(
                      message.from ?? undefined,
                    );

                    return (
                      <Box key={message.id} className="pt-0 pb-2">
                        <Box className="mb-4 flex w-full flex-col items-start justify-start gap-1">
                          <Box className="flex w-full flex-row items-center justify-between">
                            <Box className="flex flex-row items-center gap-2">
                              <Box className="w-15">
                                <Chip
                                  className={shapeVariants({ shape: "sm" })}
                                  variant="soft"
                                  size="sm"
                                >
                                  From
                                </Chip>
                              </Box>
                              <Text className="text-sm text-zinc-300">
                                {senderName}
                              </Text>
                              <Text className="text-xs font-light text-zinc-500">
                                {senderEmail}
                              </Text>
                            </Box>
                            <Text className="text-xs text-zinc-400">
                              {formatTime(message.time ?? null)}
                            </Text>
                          </Box>
                          <Box className="flex flex-row items-center gap-2">
                            <Box className="w-15">
                              <Chip
                                className={shapeVariants({ shape: "sm" })}
                                variant="soft"
                                size="sm"
                              >
                                Subject
                              </Chip>
                            </Box>
                            <Box className="text-sm font-medium text-zinc-300">
                              {message.subject}
                            </Box>
                          </Box>
                        </Box>
                        {message.body && (
                          <Box className="mt-3">
                            <EmailBodyRenderer
                              body={message.body}
                              content={message.content}
                            />
                          </Box>
                        )}
                      </Box>
                    );
                  })}
                </Box>
              </ScrollShadow>
            </Box>
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </Box>
  );
}
