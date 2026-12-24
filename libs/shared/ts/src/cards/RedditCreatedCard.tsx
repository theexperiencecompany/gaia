import { Box, Chip, ExternalLink, ScrollShadow, Text } from "@card-kit";
import { CheckmarkCircle02Icon, LinkSquare02Icon } from "@icons";
import type {
  RedditCardCommentCreated,
  RedditCardPostCreated,
} from "../api/generated";
import { RedditIcon } from "./brand-icons";
import { CollapsibleList } from "./CollapsibleList";

interface RedditCreatedCardProps {
  posts?: RedditCardPostCreated[];
  comments?: RedditCardCommentCreated[];
  isCollapsible?: boolean;
}

export function RedditCreatedCard({
  posts = [],
  comments = [],
  isCollapsible = true,
}: Readonly<RedditCreatedCardProps>) {
  const totalCount = posts.length + comments.length;
  if (totalCount === 0) return null;

  const allItems = [
    ...posts.map((p) => ({ type: "post" as const, data: p })),
    ...comments.map((c) => ({ type: "comment" as const, data: c })),
  ];

  const content = (
    <Box className="w-full max-w-2xl rounded-3xl bg-zinc-800 p-3 text-white">
      <ScrollShadow className="max-h-[400px] divide-y divide-gray-700">
        {allItems.map((item) => (
          <Box key={item.data.id} className="space-y-3 p-3">
            <Box className="flex items-center gap-2">
              <CheckmarkCircle02Icon className="h-5 w-5 text-green-400" />
              <Text className="text-sm font-semibold text-green-400">
                {item.type === "post"
                  ? "Post Created Successfully!"
                  : "Comment Posted Successfully!"}
              </Text>
              <Chip
                size="sm"
                variant="soft"
                className="ml-auto bg-green-900/30 text-xs text-green-300"
              >
                Just now
              </Chip>
            </Box>

            <Box className="text-sm text-gray-300">{item.data.message}</Box>

            <Box className="flex items-center justify-between pt-2">
              {item.data.id && (
                <Box className="text-xs text-gray-500">
                  ID:{" "}
                  <Text className="font-mono text-gray-400">
                    {item.data.id}
                  </Text>
                </Box>
              )}

              {item.data.permalink && (
                <ExternalLink
                  href={`https://reddit.com${item.data.permalink}`}
                  className="ml-auto flex items-center gap-1.5 text-xs text-[#FF4500] transition-colors hover:text-orange-300"
                >
                  View on Reddit
                  <LinkSquare02Icon className="h-3.5 w-3.5" />
                </ExternalLink>
              )}
              {item.type === "post" &&
                !item.data.permalink &&
                (item.data as RedditCardPostCreated).url && (
                  <ExternalLink
                    href={(item.data as RedditCardPostCreated).url || ""}
                    className="ml-auto flex items-center gap-1.5 text-xs text-[#FF4500] transition-colors hover:text-orange-300"
                  >
                    View on Reddit
                    <LinkSquare02Icon className="h-3.5 w-3.5" />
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
      icon={<RedditIcon color="#FF4500" width={20} height={20} />}
      count={totalCount}
      label={totalCount === 1 ? "Action Completed" : "Actions Completed"}
      isCollapsible={isCollapsible}
    >
      {content}
    </CollapsibleList>
  );
}
