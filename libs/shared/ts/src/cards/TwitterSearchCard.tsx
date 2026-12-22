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
import { formatCompactNumber } from "../utils";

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
function TwitterCard({ tweet }: { tweet: TwitterSearchTweet }) {
  const author = tweet.author || { username: "unknown", name: "Unknown" };
  // A tweet whose author the API could not resolve carries only a name and handle.
  const profile = "verified" in author ? author : undefined;
  const metrics = tweet.public_metrics || {};

  return (
    <ExternalLink
      href={`https://twitter.com/${author.username}/status/${tweet.id}`}
      className="group relative flex w-full cursor-pointer flex-col gap-2 rounded-xl border border-zinc-700 bg-zinc-900/50 p-4 text-left backdrop-blur-sm transition-colors hover:border-zinc-600 hover:bg-zinc-900/70"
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
              <CheckmarkBadge02Icon className="h-4 w-4 text-[#1d9bf0] shrink-0" />
            )}
          </Box>
          <Box className="flex items-center gap-1 text-xs text-zinc-400">
            <Text>@{author.username}</Text>
            {tweet.created_at && (
              <>
                <Text>·</Text>
                <Text>{formatDate(tweet.created_at)}</Text>
              </>
            )}
          </Box>
        </Box>

        <Link01Icon className="h-4 w-4 text-zinc-500 opacity-0 group-hover:opacity-100 transition-opacity shrink-0" />
      </Box>

      <Paragraph className="text-sm text-foreground leading-relaxed whitespace-pre-wrap">
        {tweet.text}
      </Paragraph>

      <Box className="flex items-center gap-6 pt-2 text-zinc-400">
        <Box className="flex items-center gap-1.5 text-xs hover:text-pink-500 transition-colors">
          <FavouriteIcon className="h-4 w-4" />
          <Text>{formatCompactNumber(metrics.like_count ?? 0)}</Text>
        </Box>
        <Box className="flex items-center gap-1.5 text-xs hover:text-[#1d9bf0] transition-colors">
          <MessageIcon className="h-4 w-4" />
          <Text>{formatCompactNumber(metrics.reply_count ?? 0)}</Text>
        </Box>
        <Box className="flex items-center gap-1.5 text-xs hover:text-green-500 transition-colors">
          <RepeatIcon className="h-4 w-4" />
          <Text>{formatCompactNumber(metrics.retweet_count ?? 0)}</Text>
        </Box>

        <Box className="flex items-center gap-1.5 text-xs hover:text-[#1d9bf0] transition-colors">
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
}: {
  twitter_search_data: TwitterSearchData;
}) {
  const { tweets, result_count } = twitter_search_data;

  if (!tweets || tweets.length === 0) {
    return (
      <Box className="mt-3 p-4 text-center text-zinc-400">No tweets found.</Box>
    );
  }

  return (
    <Box className="mt-3 flex w-full flex-col gap-3">
      {result_count != null && result_count > 0 && (
        <Paragraph className="text-xs text-zinc-400 px-1">
          Found {result_count} tweet{result_count !== 1 ? "s" : ""}
        </Paragraph>
      )}
      <Box className="flex flex-col gap-2">
        {tweets.map((tweet) => (
          <TwitterCard key={tweet.id} tweet={tweet} />
        ))}
      </Box>
    </Box>
  );
}
