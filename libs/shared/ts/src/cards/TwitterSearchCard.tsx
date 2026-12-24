import { Avatar, Box, ExternalLink, Paragraph, Text } from "@card-kit";
import {
  CheckmarkBadge02Icon,
  FavouriteIcon,
  Link01Icon,
  MessageIcon,
  RepeatIcon,
  ShareIcon,
} from "@icons";
import { format, parseISO } from "date-fns";
import type {
  TwitterSearchCard as TwitterSearchData,
  TwitterSearchTweet,
} from "../api/generated";
import { formatCompactNumber } from "../utils/formatters";
import { TwitterIcon } from "./brand-icons";
import { CollapsibleList } from "./CollapsibleList";
import { surfaceVariants } from "./surface";

const formatDate = (dateStr?: string) => {
  if (!dateStr) return "";
  try {
    return format(parseISO(dateStr), "MMM d, yyyy");
  } catch {
    return dateStr;
  }
};

/**
 * Twitter Card Component - Displays a tweet with author info and engagement metrics.
 * Styled to closely match the real Twitter/X interface.
 */
function TwitterCard({ tweet }: Readonly<{ tweet: TwitterSearchTweet }>) {
  const author = tweet.author || { username: "unknown", name: "Unknown" };
  // A tweet whose author the API could not resolve carries only a name and handle.
  const profile = "verified" in author ? author : undefined;
  const metrics = tweet.public_metrics || {};

  return (
    <ExternalLink
      href={`https://twitter.com/${author.username}/status/${tweet.id}`}
      className={surfaceVariants({
        className:
          "group relative flex w-full cursor-pointer flex-col gap-2 text-left transition-colors hover:bg-card-hover",
      })}
    >
      {/* Author Row */}
      <Box className="flex items-start gap-3">
        <Avatar
          src={profile?.profile_image_url}
          name={author.name}
          className="h-10 w-10 text-sm"
        />

        <Box className="flex flex-col min-w-0 flex-1">
          <Box className="flex items-center gap-1">
            <Text className="font-semibold text-foreground text-sm truncate">
              {author.name}
            </Text>
            {profile?.verified && (
              <CheckmarkBadge02Icon className="h-4 w-4 text-x-blue shrink-0" />
            )}
          </Box>
          <Box className="flex items-center gap-1 text-xs text-ink-muted">
            <Text>@{author.username}</Text>
            {tweet.created_at && (
              <>
                <Text>·</Text>
                <Text>{formatDate(tweet.created_at)}</Text>
              </>
            )}
          </Box>
        </Box>

        <Link01Icon className="h-4 w-4 text-ink-faint opacity-0 group-hover:opacity-100 transition-opacity shrink-0" />
      </Box>

      <Paragraph className="text-sm text-foreground leading-relaxed whitespace-pre-wrap">
        {tweet.text}
      </Paragraph>

      <Box className="flex items-center gap-6 pt-2 text-ink-muted">
        <Box className="flex items-center gap-1.5 text-xs hover:text-tag-pink transition-colors">
          <FavouriteIcon className="h-4 w-4" />
          <Text>{formatCompactNumber(metrics.like_count ?? 0)}</Text>
        </Box>
        <Box className="flex items-center gap-1.5 text-xs hover:text-x-blue transition-colors">
          <MessageIcon className="h-4 w-4" />
          <Text>{formatCompactNumber(metrics.reply_count ?? 0)}</Text>
        </Box>
        <Box className="flex items-center gap-1.5 text-xs hover:text-success transition-colors">
          <RepeatIcon className="h-4 w-4" />
          <Text>{formatCompactNumber(metrics.retweet_count ?? 0)}</Text>
        </Box>

        <Box className="flex items-center gap-1.5 text-xs hover:text-x-blue transition-colors">
          <ShareIcon className="h-4 w-4" />
        </Box>
      </Box>
    </ExternalLink>
  );
}

/**
 * Twitter Search Section - Displays a list of tweets from search results.
 */
export function TwitterSearchCard({
  twitter_search_data,
}: Readonly<{
  twitter_search_data: TwitterSearchData;
}>) {
  const { tweets } = twitter_search_data;

  if (!tweets || tweets.length === 0) {
    return (
      <Box className="p-4 text-center text-sm text-ink-muted">
        No posts found.
      </Box>
    );
  }

  return (
    <CollapsibleList
      icon={<TwitterIcon width={20} height={20} />}
      count={tweets.length}
      label="Post"
    >
      <Box className="flex flex-col gap-2">
        {tweets.map((tweet) => (
          <TwitterCard key={tweet.id} tweet={tweet} />
        ))}
      </Box>
    </CollapsibleList>
  );
}
