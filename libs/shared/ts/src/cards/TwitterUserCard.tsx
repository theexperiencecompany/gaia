import {
  Avatar,
  Box,
  ExternalLink,
  Paragraph,
  ScrollShadow,
  Text,
} from "@card-kit";
import {
  Calendar01Icon,
  CheckmarkBadge02Icon,
  LinkIcon,
  MapsIcon,
} from "@icons";
import { format, parseISO } from "date-fns";
import type { TwitterUserCard as TwitterUserData } from "../api/generated";
import { formatCompactNumber } from "../utils";
import { TwitterIcon } from "./brand-icons";
import { CollapsibleList } from "./CollapsibleList";

const formatJoinDate = (dateStr?: string) => {
  if (!dateStr) return "";
  try {
    return format(parseISO(dateStr), "MMMM yyyy");
  } catch {
    return dateStr;
  }
};

/**
 * Twitter User Card - Displays a user profile with metrics.
 * Styled to closely match the real Twitter/X profile card.
 */
function Profile({ user }: { user: TwitterUserData }) {
  const metrics = user.public_metrics || {};

  return (
    <Box className="group relative flex w-full flex-col gap-3 rounded-xl border border-zinc-700 bg-zinc-900/50 p-4 backdrop-blur-sm transition-colors hover:border-zinc-600 hover:bg-zinc-900/70">
      {/* Stretched over the card, so a press anywhere opens the profile. */}
      <ExternalLink
        href={`https://twitter.com/${user.username}`}
        aria-label={`Open @${user.username} profile on X`}
        className="absolute inset-0 z-10 cursor-pointer rounded-xl"
      />

      {/* Header */}
      <Box className="relative flex items-start justify-between">
        <Box className="flex items-start gap-3">
          <Avatar
            src={user.profile_image_url}
            name={user.name}
            className="h-12 w-12 text-lg"
          />

          <Box className="flex flex-col min-w-0">
            <Box className="flex items-center gap-1">
              <Text className="font-bold text-foreground text-sm truncate">
                {user.name}
              </Text>
              {user.verified && (
                <CheckmarkBadge02Icon className="h-4 w-4 text-[#1d9bf0] shrink-0" />
              )}
            </Box>
            <Text className="text-xs text-zinc-400">@{user.username}</Text>
          </Box>
        </Box>
      </Box>

      {/* Bio */}
      {user.description && (
        <Paragraph className="text-sm text-foreground leading-relaxed">
          {user.description}
        </Paragraph>
      )}

      {/* Meta Info */}
      <Box className="flex flex-wrap items-center gap-3 text-xs text-zinc-400">
        {user.location && (
          <Box className="flex items-center gap-1">
            <MapsIcon className="h-3.5 w-3.5" />
            <Text>{user.location}</Text>
          </Box>
        )}
        {user.url && (
          <Box className="flex items-center gap-1">
            <LinkIcon className="h-3.5 w-3.5" />
            <Text className="text-[#1d9bf0] hover:underline truncate max-w-[150px]">
              {user.url.replace(/^https?:\/\//, "").replace(/\/$/, "")}
            </Text>
          </Box>
        )}
        {user.created_at && (
          <Box className="flex items-center gap-1">
            <Calendar01Icon className="h-3.5 w-3.5" />
            <Text>Joined {formatJoinDate(user.created_at)}</Text>
          </Box>
        )}
      </Box>

      {/* Stats */}
      <Box className="flex items-center gap-4 text-sm">
        <Box className="flex items-center gap-1">
          <Text className="font-bold text-foreground">
            {formatCompactNumber(metrics.following_count ?? 0)}
          </Text>
          <Text className="text-zinc-400">Following</Text>
        </Box>
        <Box className="flex items-center gap-1">
          <Text className="font-bold text-foreground">
            {formatCompactNumber(metrics.followers_count ?? 0)}
          </Text>
          <Text className="text-zinc-400">Followers</Text>
        </Box>
      </Box>
    </Box>
  );
}

/**
 * Twitter User Section - Displays a list of Twitter users.
 * Used for search results, followers, and following lists.
 */
export function TwitterUserCard({
  twitter_user_data,
  title,
  backgroundColor = "bg-zinc-800",
  maxHeight = "max-h-[400px]",
  isCollapsible = true,
}: {
  twitter_user_data: TwitterUserData[];
  title?: string;
  backgroundColor?: string;
  maxHeight?: string;
  isCollapsible?: boolean;
}) {
  if (!twitter_user_data || twitter_user_data.length === 0) {
    return (
      <Box className="mt-3 p-4 text-center text-zinc-400">No users found.</Box>
    );
  }

  const content = (
    <Box
      className={`w-full max-w-2xl rounded-3xl ${backgroundColor} p-3 text-white`}
    >
      {/* Twitter User List */}
      <ScrollShadow className={`${maxHeight} flex flex-col gap-2`}>
        {twitter_user_data.map((user) => (
          <Profile key={user.id} user={user} />
        ))}
      </ScrollShadow>
    </Box>
  );

  return (
    <CollapsibleList
      icon={<TwitterIcon width={20} height={20} />}
      count={twitter_user_data.length}
      label={title || "Twitter User"}
      isCollapsible={isCollapsible}
    >
      {content}
    </CollapsibleList>
  );
}
