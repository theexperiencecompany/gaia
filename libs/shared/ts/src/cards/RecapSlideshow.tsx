import { Box, Button, Paragraph, Picture, Press } from "@card-kit";
import { useArrowKeys, useOpenImage } from "@card-kit/app";
import { FullScreenIcon } from "@icons";
import { useCallback, useState } from "react";
import { ChevronLeft, ChevronRight } from "./brand-icons";

export interface RecapShot {
  index: number;
  url: string;
  /** What the agent was doing at this step ("Searching for …"). */
  caption?: string | null;
}

/**
 * Navigable slideshow of a browser task's steps — the task prompt as a header,
 * the step screenshot with edge arrows, the current step's caption, a counter,
 * and a filmstrip. Shared by the chat task card and the settings history.
 */
export function RecapSlideshow({
  shots,
  title,
  enableKeyboard = false,
}: Readonly<{
  shots: RecapShot[];
  title?: string;
  /** When true (e.g. the full-screen modal), left/right arrow keys navigate. */
  enableKeyboard?: boolean;
}>) {
  const openImage = useOpenImage();
  const [idx, setIdx] = useState(0);
  const count = shots.length;
  const go = useCallback(
    (i: number) => setIdx(Math.max(0, Math.min(count - 1, i))),
    [count],
  );

  useArrowKeys(enableKeyboard, (step) =>
    setIdx((i) => Math.max(0, Math.min(count - 1, i + step))),
  );

  if (count === 0) return null;
  const safeIdx = Math.min(idx, count - 1);
  const current = shots[safeIdx];
  const caption = current.caption?.trim();
  const atStart = safeIdx <= 0;
  const atEnd = safeIdx >= count - 1;

  return (
    <Box className="overflow-hidden rounded-2xl bg-zinc-900">
      {title && (
        <Box className="px-4 py-3">
          <Paragraph className="text-xs font-medium text-zinc-500">
            Task
          </Paragraph>
          <Paragraph className="mt-0.5 line-clamp-2 text-sm leading-snug text-zinc-200">
            {title}
          </Paragraph>
        </Box>
      )}
      <Box className="group relative bg-zinc-950">
        <Press
          onPress={() => openImage(current.url)}
          className="block w-full"
          aria-label={`Enlarge step ${current.index} screenshot`}
        >
          <Picture
            src={current.url}
            alt={`Step ${current.index} screenshot`}
            width={1280}
            height={720}
            className="h-auto w-full"
          />
          <Box className="pointer-events-none absolute right-2.5 top-2.5 flex size-7 items-center justify-center rounded-full bg-black/45 text-white opacity-0 backdrop-blur-sm transition group-hover:opacity-100">
            <FullScreenIcon className="size-3.5" />
          </Box>
        </Press>
        {!atStart && (
          <Button
            shape="pill"
            variant="scrim"
            isIconOnly
            size="sm"
            className="absolute left-2.5 top-1/2 -translate-y-1/2 opacity-0 transition group-hover:opacity-100"
            aria-label="Previous step"
            onPress={() => go(safeIdx - 1)}
          >
            <ChevronLeft className="size-4" />
          </Button>
        )}
        {!atEnd && (
          <Button
            shape="pill"
            variant="scrim"
            isIconOnly
            size="sm"
            className="absolute right-2.5 top-1/2 -translate-y-1/2 opacity-0 transition group-hover:opacity-100"
            aria-label="Next step"
            onPress={() => go(safeIdx + 1)}
          >
            <ChevronRight className="size-4" />
          </Button>
        )}
      </Box>

      <Box className="px-4 py-3 text-center">
        {caption && (
          <Paragraph className="truncate text-sm font-medium text-zinc-100">
            {caption}
          </Paragraph>
        )}
        <Paragraph
          className={`text-xs tabular-nums text-zinc-500 ${caption ? "mt-0.5" : ""}`}
        >
          Step {safeIdx + 1} / {count}
        </Paragraph>
      </Box>

      {count > 1 && (
        <Box className="flex gap-2 overflow-x-auto p-2.5">
          {shots.map((s, i) => (
            <Press
              key={`recap-thumb-${s.index}`}
              onPress={() => go(i)}
              aria-label={`Go to step ${s.index}`}
              className={`shrink-0 overflow-hidden rounded-lg transition ${
                i === safeIdx
                  ? "opacity-100 ring-2 ring-accent"
                  : "opacity-60 ring-1 ring-white/10 hover:opacity-100 hover:ring-white/25"
              }`}
            >
              <Picture
                src={s.url}
                alt=""
                width={96}
                height={54}
                className="h-[52px] w-[92px] object-cover"
              />
            </Press>
          ))}
        </Box>
      )}
    </Box>
  );
}
