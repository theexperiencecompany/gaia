import { Box, LinkButton, Picture, Text } from "@card-kit";
import type React from "react";
import type { GoogleDocsData } from "../chat";
import { formatDate } from "../utils/dateUtils";

interface GoogleDocsCardProps {
  google_docs_data: GoogleDocsData;
}

export const GoogleDocsCard: React.FC<GoogleDocsCardProps> = ({
  google_docs_data,
}) => {
  const { document, message, action } = google_docs_data;

  if (document) {
    return (
      <Box className="mt-3 h-fit">
        <Box className="mb-2">
          <Text className="text-sm text-ink-ghost">{message}</Text>
        </Box>
        <Box className="space-y-2 space-x-2">
          <LinkButton
            href={document.url}
            key={document.id}
            variant="default-soft"
            className="max-w-60 min-w-60 h-14 justify-start"
          >
            <Picture
              src={"/images/icons/googledocs.webp"}
              alt="Google docs logo"
              width={25}
              height={25}
            />
            <Box className="flex flex-1 flex-col items-start">
              <Text className="text-left text-sm font-medium">
                {document.title}
              </Text>
              <Box className="flex gap-2 text-xs text-ink-muted">
                <Text>
                  Modified: {formatDate(document.modified_time, "numeric")}
                </Text>
                {action && (
                  <Text className="capitalize">
                    {action === "create"
                      ? "Created"
                      : action === "update"
                        ? "Updated"
                        : action === "share"
                          ? "Shared"
                          : action === "list"
                            ? "Listed"
                            : action}
                  </Text>
                )}
              </Box>
            </Box>
          </LinkButton>
        </Box>
      </Box>
    );
  }

  return null;
};
