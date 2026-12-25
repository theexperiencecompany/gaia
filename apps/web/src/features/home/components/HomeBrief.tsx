"use client";

import { foldedBrief } from "@shared/cards/brief";
import { surfaceVariants } from "@shared/cards/surface";
import { isToday, parseISO } from "date-fns";
import Image from "next/image";

import { BriefingFold, BriefTrigger } from "@/features/briefing";
import { useBriefingsQuery } from "@/features/briefing/hooks/useBriefingsQuery";
import { cn } from "@/lib/utils";

/** Today's brief as the letter it is, to open where it lies; nothing on a day without one. */
export function HomeBrief() {
  const { data } = useBriefingsQuery();
  const latest = data?.pages[0]?.briefings[0];
  if (!latest || !isToday(parseISO(latest.date))) return null;
  const brief = foldedBrief(latest);
  return (
    <BriefingFold brief={brief} briefingId={latest.briefing_id}>
      {(trigger) => (
        <BriefTrigger
          trigger={trigger}
          onPress={() => trigger.open()}
          aria-label={`Open today's brief: ${brief.headline}`}
          className={cn(
            "group relative flex w-full flex-col-reverse overflow-hidden text-left @2xl:h-44 @2xl:flex-row",
            surfaceVariants({ pad: "none" }),
          )}
        >
          <span className="flex-1 p-5">
            <span
              title={brief.headline}
              className="line-clamp-3 max-w-md text-lg leading-6 font-medium tracking-tight text-balance text-ink"
            >
              {brief.headline}
            </span>
            <span className="mt-3 block text-sm text-ink-muted transition-colors group-hover:text-ink">
              Open today's brief
            </span>
          </span>
          {brief.imageUrl && (
            <span className="relative h-36 overflow-hidden @2xl:mr-10 @2xl:h-auto @2xl:w-72">
              {/* A signed, per-reader URL: served as is, never through the shared image optimizer. */}
              <Image
                src={brief.imageUrl}
                alt=""
                width={600}
                height={900}
                unoptimized
                className="absolute top-3 left-1/2 w-64 max-w-none -translate-x-1/2 rotate-2 transition-[rotate,translate] duration-500 ease-out group-hover:-translate-y-1 group-hover:-rotate-1 motion-reduce:transition-none"
              />
            </span>
          )}
        </BriefTrigger>
      )}
    </BriefingFold>
  );
}
