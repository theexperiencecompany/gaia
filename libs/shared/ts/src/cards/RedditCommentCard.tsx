import { Box, ExternalLink, Paragraph, ScrollShadow, Text } from "@card-kit";
import { ArrowUp02Icon, RedditIcon, UserCircle02Icon } from "@icons";
import type { RedditCardComment } from "../api/generated";
import { formatCompactNumber } from "../utils/formatters";
import { CollapsibleList } from "./CollapsibleList";
import { formatPostTime } from "./reddit-format";

interface RedditCommentCardProps {
  comments?: RedditCardComment[] | null;
  backgroundColor?: string;
  maxHeight?: string;
  isCollapsible?: boolean;
}

export function RedditCommentCard({
  comments,
  backgroundColor = "bg-zinc-800",
  maxHeight = "max-h-[500px]",
  isCollapsible = true,
}: Readonly<RedditCommentCardProps>) {
  if (!comments || comments.length === 0) {
    return null;
  }

  const content = (
    <Box
      className={`w-full max-w-2xl rounded-3xl ${backgroundColor} p-3 text-white`}
    >
      <ScrollShadow className={`${maxHeight} space-y-3`}>
        {comments.map((comment) => (
          <Box
            key={comment.id}
            className="rounded-xl border border-zinc-700 bg-zinc-900/50 p-3 transition-colors hover:border-zinc-600"
          >
            <Box className="space-y-2">
              {/* Author & Meta */}
              <Box className="flex items-center justify-between gap-2">
                <Box className="flex items-center gap-2 text-xs">
                  <UserCircle02Icon className="h-3.5 w-3.5 text-gray-400" />
                  <Text
                    className={`font-medium ${comment.is_submitter ? "text-blue-400" : "text-gray-300"}`}
                  >
                    u/{comment.author}
                  </Text>
                  {comment.is_submitter && (
                    <Text className="rounded bg-blue-900/40 px-1.5 py-0.5 text-[10px] font-medium text-blue-400">
                      OP
                    </Text>
                  )}
                  <Text className="text-gray-500">•</Text>
                  <Text className="text-gray-500">
                    {formatPostTime(comment.created_utc)}
                  </Text>
                </Box>

                {/* Score */}
                <Box className="flex items-center gap-1 text-xs text-[#FF4500]">
                  <ArrowUp02Icon width={18} height={18} />
                  <Text className="font-medium">
                    {formatCompactNumber(comment.score)}
                  </Text>
                </Box>
              </Box>

              {/* Comment Body */}
              <Paragraph className="text-sm leading-relaxed text-gray-200">
                {comment.body}
              </Paragraph>

              {/* Permalink */}
              {comment.permalink && (
                <ExternalLink
                  href={`https://reddit.com${comment.permalink}`}
                  className="inline-block text-xs text-[#FF4500] transition-colors hover:text-orange-300"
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
