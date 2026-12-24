import {
  Box,
  ExternalLink,
  Heading,
  Paragraph,
  ScrollShadow,
  Text,
} from "@card-kit";
import { track } from "@card-kit/app";
import { ArrowUp02Icon, BubbleChatIcon } from "@icons";
import type { RedditCardSearchPost } from "../api/generated";
import { formatCompactNumber } from "../utils/formatters";
import { REDDIT_ORANGE, RedditIcon } from "./brand-icons";
import { CollapsibleList } from "./CollapsibleList";
import { formatPostTime } from "./reddit-format";

interface RedditSearchCardProps {
  posts?: RedditCardSearchPost[] | null;
  backgroundColor?: string;
  maxHeight?: string;
  isCollapsible?: boolean;
}

export function RedditSearchCard({
  posts,
  backgroundColor = "bg-card",
  maxHeight = "max-h-[400px]",
  isCollapsible = true,
}: Readonly<RedditSearchCardProps>) {
  if (!posts || posts.length === 0) return null;

  const content = (
    <Box
      className={`w-full max-w-2xl rounded-3xl ${backgroundColor} p-3 text-ink-strong`}
    >
      <ScrollShadow className={`${maxHeight} divide-y divide-line-strong`}>
        {posts.map((post) => (
          <Box
            className="group w-full cursor-pointer p-3 transition-colors hover:bg-tint"
            key={post.id}
          >
            <ExternalLink
              href={`https://reddit.com${post?.permalink}`}
              onPress={() => {
                track("reddit:post_viewed", {
                  subreddit: post.subreddit,
                  score: post.score,
                  num_comments: post.num_comments,
                  has_selftext: Boolean(post.selftext),
                  has_external_link: Boolean(post.url),
                });
              }}
            >
              <Box className="space-y-2">
                {/* Header */}
                <Box className="flex items-start justify-between gap-2">
                  <Box className="min-w-0 flex-1">
                    <Box className="mb-1 flex items-center gap-1.5 text-xs">
                      <Text className="font-semibold text-reddit">
                        {post.subreddit}
                      </Text>
                      <Text className="text-ink-faint">•</Text>
                      <Text className="text-ink-faint">u/{post.author}</Text>
                      <Text className="text-ink-faint">•</Text>
                      <Text className="text-ink-faint">
                        {formatPostTime(post.created_utc)}
                      </Text>
                    </Box>
                    <Heading className="line-clamp-2 text-sm leading-snug font-medium text-ink-strong group-hover:text-reddit">
                      {post.title}
                    </Heading>
                  </Box>
                </Box>

                {/* Content preview */}
                {post.selftext && (
                  <Paragraph className="line-clamp-2 text-xs leading-relaxed text-ink-muted">
                    {post.selftext}
                  </Paragraph>
                )}

                {/* Stats */}
                <Box className="flex items-center gap-3 text-xs">
                  <Box className="flex items-center gap-1 text-reddit">
                    <ArrowUp02Icon width={18} height={18} />
                    <Text className="font-medium">
                      {formatCompactNumber(post.score)}
                    </Text>
                  </Box>
                  <Box className="flex items-center gap-1 text-ink-muted">
                    <BubbleChatIcon className="h-3.5 w-3.5" />
                    <Text>{formatCompactNumber(post.num_comments)}</Text>
                  </Box>
                </Box>
              </Box>
            </ExternalLink>
          </Box>
        ))}
      </ScrollShadow>
    </Box>
  );

  return (
    <CollapsibleList
      icon={<RedditIcon color={REDDIT_ORANGE} width={20} height={20} />}
      count={posts.length}
      label="Reddit Post"
      isCollapsible={isCollapsible}
    >
      {content}
    </CollapsibleList>
  );
}
