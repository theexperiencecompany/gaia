import {
  Box,
  Button,
  Picture,
  PopIn,
  Popup,
  Press,
  ScrollShadow,
  Skeleton,
  Text,
} from "@card-kit";
import { useOpenImage } from "@card-kit/app";
import { CircleArrowRight02Icon, NewsIcon } from "@icons";
import { useState } from "react";
import type { SearchResultsData } from "../api/generated";
import type { WebResult } from "../chat";
import { CollapsibleList } from "./CollapsibleList";
import { Favicon, LinkRows } from "./LinkRows";
import { safeUrl } from "./safeUrl";

const STACKED_ICONS = 4;
const IMAGES_SHOWN = 5;

interface SearchResultsCardProps {
  search_results: Partial<Pick<SearchResultsData, "web" | "images" | "news">>;
}

export function SearchResultsCard({
  search_results: { web, images, news },
}: Readonly<SearchResultsCardProps>) {
  return (
    <Box className="w-full space-y-4">
      {web && web.length > 0 && <Sources web={web} />}
      {images && images.length > 0 && (
        // Keyed by payload so a new result set starts from its first page.
        <ImageResults key={images.join("|")} images={images} />
      )}
      {news && news.length > 0 && (
        <CollapsibleList
          icon={<NewsIcon width={20} height={20} />}
          count={news.length}
          label="News result"
        >
          <LinkRows links={news} />
        </CollapsibleList>
      )}
    </Box>
  );
}

function ImageResults({ images }: Readonly<{ images: string[] }>) {
  const openImage = useOpenImage();
  const [broken, setBroken] = useState<ReadonlySet<string>>(new Set());
  const [startIndex, setStartIndex] = useState(0);

  const working = images.filter((url) => !broken.has(url));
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
    <Box className="my-2 flex items-center -space-x-14">
      {shown.map((url, index) => (
        <ImageItem
          key={url}
          url={url}
          index={index}
          isAlone={shown.length === 1}
          onPress={() => openImage(url)}
          onError={() => setBroken((prev) => new Set(prev).add(url))}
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

function ImageItem({
  url,
  index,
  isAlone,
  onPress,
  onError,
}: Readonly<ImageItemProps>) {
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

function Sources({ web }: Readonly<{ web: WebResult[] }>) {
  return (
    <Box className="flex justify-start">
      <Popup
        label={
          <>
            <Box className="flex -space-x-2">
              {web.slice(0, STACKED_ICONS).map(({ url, title }) => (
                <Box
                  key={url + title}
                  className="flex size-5 items-center justify-center rounded-full bg-zinc-800"
                >
                  <Favicon host={safeUrl(url)?.hostname} />
                </Box>
              ))}
            </Box>
            <Text className="text-zinc-300">
              {web.length} {web.length === 1 ? "source" : "sources"}
            </Text>
          </>
        }
      >
        <ScrollShadow className="max-h-80 w-full max-w-lg">
          <LinkRows links={web} />
        </ScrollShadow>
      </Popup>
    </Box>
  );
}
