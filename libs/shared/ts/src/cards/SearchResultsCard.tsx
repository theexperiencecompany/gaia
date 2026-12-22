import {
  Box,
  Button,
  ExternalLink,
  Heading,
  Paragraph,
  Picture,
  PopIn,
  Popup,
  Press,
  Skeleton,
  Text,
} from "@card-kit";
import { useOpenImage } from "@card-kit/app";
import { CircleArrowRight02Icon, NewsIcon } from "@icons";
import { useState } from "react";
import type { SearchResultsData } from "../api/generated";
import type { NewsResult, WebResult } from "../chat";
import { faviconUrl } from "./favicon";
import { safeUrl } from "./safeUrl";

const FAVICON_PX = 64;
const IMAGES_SHOWN = 5;

interface SearchResultsCardProps {
  search_results: Partial<Pick<SearchResultsData, "web" | "images" | "news">>;
}

export function SearchResultsCard({
  search_results: { web, images, news },
}: SearchResultsCardProps) {
  return (
    <Box className="w-full space-y-6">
      {web && web.length > 0 && <Sources web={web} />}
      {images && images.length > 0 && (
        // Keyed by payload so a new result set starts from its first page.
        <ImageResults key={images.join("|")} images={images} />
      )}
      {news && news.length > 0 && <NewsResults news={news} />}
    </Box>
  );
}

function ImageResults({ images }: { images: string[] }) {
  const openImage = useOpenImage();
  const [broken, setBroken] = useState<readonly string[]>([]);
  const [startIndex, setStartIndex] = useState(0);

  const working = images.filter((url) => !broken.includes(url));
  if (working.length === 0) return null;

  const shown = working.slice(startIndex, startIndex + IMAGES_SHOWN);
  const nextStart = startIndex + IMAGES_SHOWN;
  const remaining = working.length - nextStart;
  // The last page's button wraps round, so it counts the first page.
  const nextCount =
    remaining > 0
      ? remaining
      : Math.min(IMAGES_SHOWN, working.length - IMAGES_SHOWN);

  return (
    <Box className="my-4 flex items-center -space-x-14">
      {shown.map((url, index) => (
        <ImageItem
          key={url}
          url={url}
          index={index}
          isAlone={shown.length === 1}
          onPress={() => openImage(url)}
          onError={() => setBroken((prev) => [...prev, url])}
        />
      ))}
      {working.length > IMAGES_SHOWN && (
        <Button
          onPress={() =>
            setStartIndex(nextStart >= working.length ? 0 : nextStart)
          }
          className={`relative z-10 flex h-32 w-32 shrink-0 flex-col items-center justify-center gap-1.5 shadow-sm ${tilt(shown.length)}`}
          variant="tertiary"
          shape="xl"
          tone="dim"
          hoverTone="white"
        >
          <Text className="text-base font-semibold">+{nextCount}</Text>
          <CircleArrowRight02Icon
            width={16}
            height={16}
            className="opacity-70"
          />
        </Button>
      )}
    </Box>
  );
}

const tilt = (index: number) => (index % 2 === 0 ? "rotate-8" : "-rotate-8");

interface ImageItemProps {
  url: string;
  index: number;
  isAlone: boolean;
  onPress: () => void;
  onError: () => void;
}

function ImageItem({ url, index, isAlone, onPress, onError }: ImageItemProps) {
  const [isLoading, setIsLoading] = useState(true);

  return (
    <PopIn
      index={index}
      className={`relative h-32 w-32 shrink-0 overflow-hidden rounded-2xl shadow-zinc-950 transition-transform duration-200 hover:z-10 hover:scale-105 ${isAlone ? "" : tilt(index)}`}
    >
      <Press
        aria-label={`Open image ${index + 1}`}
        className="h-full w-full cursor-pointer"
        onPress={onPress}
      >
        {isLoading && (
          <Box className="absolute inset-0 z-10">
            <Skeleton className="h-full w-full rounded-2xl" />
          </Box>
        )}
        <Picture
          src={url}
          alt={`Search result image ${index + 1}`}
          width={112}
          height={112}
          className={`h-full w-full bg-zinc-800 object-cover transition ${isLoading ? "opacity-0" : "opacity-100"}`}
          onLoad={() => setIsLoading(false)}
          onError={onError}
        />
      </Press>
    </PopIn>
  );
}

/** A site's icon, or nothing when it has none. */
function Favicon({ host, className }: { host: string; className: string }) {
  const [isMissing, setIsMissing] = useState(false);
  if (isMissing) return null;
  return (
    <Picture
      src={faviconUrl(host, FAVICON_PX)}
      alt={`${host} favicon`}
      width={16}
      height={16}
      className={className}
      onError={() => setIsMissing(true)}
    />
  );
}

function Sources({ web }: { web: WebResult[] }) {
  return (
    <Box className="flex justify-start">
      <Popup
        label={
          <>
            <Box className="flex -space-x-3">
              {web.slice(0, 4).map((result) => {
                const host = safeUrl(result.url)?.hostname;
                return (
                  <Box
                    key={result.url + result.title}
                    className="flex h-5 w-5 items-center justify-center rounded-full border-2 border-zinc-900 bg-zinc-700"
                  >
                    {host && (
                      <Favicon
                        host={host}
                        className="h-full w-full rounded-full"
                      />
                    )}
                  </Box>
                );
              })}
            </Box>
            <Text className="font-medium text-zinc-300">Search Results</Text>
          </>
        }
      >
        <WebResults web={web} />
      </Popup>
    </Box>
  );
}

function NewsResults({ news }: { news: NewsResult[] }) {
  return (
    <Box className="space-y-2">
      {news.map((article) => (
        <Box
          key={article.url + article.title}
          className="max-w-(--breakpoint-sm) overflow-hidden rounded-lg bg-zinc-800 p-4 shadow-md transition-shadow hover:shadow-lg"
        >
          <ExternalLink
            href={article.url}
            className="flex flex-row items-center gap-2 text-accent transition-colors hover:text-white"
          >
            <NewsIcon className="size-5 shrink-0" />
            <Heading className="truncate text-lg font-medium">
              {article.title}
            </Heading>
          </ExternalLink>
          <Paragraph className="mb-1 line-clamp-2 text-sm text-zinc-200">
            {article.content}
          </Paragraph>
          {article.score !== undefined && (
            <Text className="text-xs text-zinc-400">
              Score: {article.score.toFixed(2)}
            </Text>
          )}
        </Box>
      ))}
    </Box>
  );
}

function WebResults({ web }: { web: WebResult[] }) {
  return (
    <Box className="max-h-80 w-full max-w-lg overflow-y-auto rounded-2xl bg-zinc-800/70 backdrop-blur-2xl">
      {web.map((result) => (
        <Box
          className="w-full border-b-1 border-b-zinc-700 p-4 pb-3 transition-colors hover:bg-white/5"
          key={result.url + result.title}
        >
          <WebResultRow result={result} />
        </Box>
      ))}
    </Box>
  );
}

function WebResultRow({ result }: { result: WebResult }) {
  const host = safeUrl(result.url)?.hostname;
  if (!host)
    return (
      <Box className="w-full space-y-1">
        <Heading className="truncate text-sm font-medium text-zinc-400">
          {result.title}
        </Heading>
        <Paragraph className="line-clamp-2 text-xs text-zinc-400">
          {result.content}
        </Paragraph>
      </Box>
    );
  return (
    <ExternalLink href={result.url} className="block w-full space-y-1">
      <Heading className="truncate text-sm font-medium">{result.title}</Heading>
      <Paragraph className="line-clamp-2 text-xs text-zinc-400">
        {result.content}
      </Paragraph>
      <Box className="flex items-center gap-2">
        <Favicon host={host} className="rounded-full" />
        <Text className="max-w-xs truncate text-xs text-accent hover:underline">
          {host}
        </Text>
      </Box>
    </ExternalLink>
  );
}
