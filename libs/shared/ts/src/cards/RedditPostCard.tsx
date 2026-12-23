import { Box, Chip, ExternalLink, Heading, Paragraph, Text } from "@card-kit";
import { track } from "@card-kit/app";
import { ArrowUp02Icon, BubbleChatIcon, LinkSquare02Icon } from "@icons";
import type { RedditCardPost } from "../api/generated";
import { formatCompactNumber } from "../utils/formatters";
import { formatPostTime } from "./reddit-format";

interface RedditPostCardProps {
  post: RedditCardPost;
}

export function RedditPostCard({ post }: RedditPostCardProps) {
  const link = post.permalink && {
    href: `https://reddit.com${post.permalink}`,
    onPress: () =>
      track("reddit:post_viewed", {
        subreddit: post.subreddit,
        score: post.score,
        num_comments: post.num_comments,
        has_selftext: Boolean(post.selftext),
        has_external_link: !post.is_self && Boolean(post.url),
      }),
  };

  return (
    <Box className="group w-full max-w-2xl overflow-hidden rounded-2xl border border-line-strong bg-card text-ink-strong transition-[border-color,box-shadow] hover:border-orange-600/50 hover:shadow-lg hover:shadow-orange-600/10">
      <Box className="space-y-3 p-4">
        {/* Header */}
        <Box className="flex items-start justify-between gap-3">
          <Box className="min-w-0 flex-1">
            {/* Subreddit & Author */}
            <Box className="mb-1.5 flex items-center gap-2 text-xs">
              <Text className="font-semibold text-[#FF4500]">
                {post.subreddit}
              </Text>
              <Text className="text-ink-faint">•</Text>
              <Text className="text-ink-muted">u/{post.author}</Text>
              <Text className="text-ink-faint">•</Text>
              <Text className="text-ink-faint">
                {formatPostTime(post.created_utc)}
              </Text>
            </Box>

            {/* Title */}
            {link ? (
              <ExternalLink {...link} className="block cursor-pointer">
                <Heading className="text-base leading-snug font-semibold text-ink-strong transition-colors group-hover:text-[#FF4500]">
                  {post.title}
                </Heading>
              </ExternalLink>
            ) : (
              <Heading className="text-base leading-snug font-semibold text-ink-strong">
                {post.title}
              </Heading>
            )}
          </Box>

          {/* Flair if available */}
          {post.link_flair_text && (
            <Chip
              size="sm"
              variant="soft"
              className="flex-shrink-0 bg-blue-900/30 text-xs text-blue-300"
            >
              {post.link_flair_text}
            </Chip>
          )}
        </Box>

        {/* Content Preview */}
        {post.selftext && (
          <Paragraph className="line-clamp-3 text-sm leading-relaxed text-ink-body">
            {post.selftext}
          </Paragraph>
        )}

        {/* Link Preview */}
        {!post.is_self && post.url && (
          <ExternalLink
            href={post.url}
            className="flex items-center gap-1.5 text-xs text-blue-400 hover:text-blue-300"
          >
            <LinkSquare02Icon className="h-3 w-3" />
            <Text className="truncate">{post.url}</Text>
          </ExternalLink>
        )}

        {/* Footer Stats */}
        <Box className="flex items-center gap-4 pt-2">
          {/* Upvotes */}
          <Box className="flex items-center gap-1.5 text-sm">
            <ArrowUp02Icon height={18} width={18} className="text-[#FF4500]" />
            <Text className="font-medium text-[#FF4500]">
              {formatCompactNumber(post.score)}
            </Text>
            {post.upvote_ratio && (
              <Text className="text-xs text-ink-faint">
                ({Math.round(post.upvote_ratio * 100)}%)
              </Text>
            )}
          </Box>

          {/* Comments */}
          <Box className="flex items-center gap-1.5 text-sm text-ink-muted">
            <BubbleChatIcon className="h-4 w-4" />
            <Text>{formatCompactNumber(post.num_comments)}</Text>
          </Box>

          {/* Open Link */}
          {link && (
            <ExternalLink
              {...link}
              className="ml-auto text-xs text-ink-muted transition-colors hover:text-[#FF4500]"
            >
              View on Reddit →
            </ExternalLink>
          )}
        </Box>
      </Box>
    </Box>
  );
}
