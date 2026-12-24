import { Box, ExternalLink, Paragraph, ScrollShadow, Text } from "@card-kit";
import { ArrowUp02Icon, RedditIcon, UserCircle02Icon } from "@icons";
import type { RedditCardComment } from "../api/generated";
import { formatCompactNumber } from "../utils/formatters";
import { CollapsibleList } from "./CollapsibleList";
import { formatPostTime } from "./reddit-format";
import { surfaceVariants } from "./surface";

interface RedditCommentCardProps {
  comments?: RedditCardComment[] | null;
  backgroundColor?: string;
  maxHeight?: string;
  isCollapsible?: boolean;
}

export function RedditCommentCard({
  comments,
  backgroundColor = "bg-card",
  maxHeight = "max-h-[500px]",
  isCollapsible = true,
}: Readonly<RedditCommentCardProps>) {
  if (!comments || comments.length === 0) {
    return null;
  }

  const content = (
    <Box
      className={`w-full max-w-2xl rounded-3xl ${backgroundColor} p-3 text-ink-strong`}
    >
      <ScrollShadow className={`${maxHeight} space-y-3`}>
        {comments.map((comment) => (
          <Box
            key={comment.id}
            className={surfaceVariants({
              tone: "inset",
              size: "sm",
              className:
                "border border-line-strong transition-colors hover:border-line-strong",
            })}
          >
            <Box className="space-y-2">
              {/* Author & Meta */}
              <Box className="flex items-center justify-between gap-2">
                <Box className="flex items-center gap-2 text-xs">
                  <UserCircle02Icon className="h-3.5 w-3.5 text-ink-muted" />
                  <Text
                    className={`font-medium ${comment.is_submitter ? "text-tag-blue" : "text-ink-body"}`}
                  >
                    u/{comment.author}
                  </Text>
                  {comment.is_submitter && (
                    <Text className="rounded bg-tag-blue-soft px-1.5 py-0.5 text-3xs font-medium text-tag-blue">
                      OP
                    </Text>
                  )}
                  <Text className="text-ink-faint">•</Text>
                  <Text className="text-ink-faint">
                    {formatPostTime(comment.created_utc)}
                  </Text>
                </Box>

                {/* Score */}
                <Box className="flex items-center gap-1 text-xs text-reddit">
                  <ArrowUp02Icon width={18} height={18} />
                  <Text className="font-medium">
                    {formatCompactNumber(comment.score)}
                  </Text>
                </Box>
              </Box>

              {/* Comment Body */}
              <Paragraph className="text-sm leading-relaxed text-ink">
                {comment.body}
              </Paragraph>

              {/* Permalink */}
              {comment.permalink && (
                <ExternalLink
                  href={`https://reddit.com${comment.permalink}`}
                  className="inline-block text-xs text-reddit transition-colors hover:text-tag-orange"
                >
                  View on Reddit →
                </ExternalLink>
              )}
            </Box>
          </Box>
        ))}
      </ScrollShadow>
    </Box>
  );

  return (
    <CollapsibleList
      icon={<RedditIcon width={20} height={20} />}
      count={comments.length}
      label="Comment"
      isCollapsible={isCollapsible}
    >
      {content}
    </CollapsibleList>
  );
}
