import type { Postmark } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { FIXED_LOCALE, formatDate } from "@shared/utils";
import { parseISO } from "date-fns";
import Image from "next/image";

interface PostmarkCardProps {
  postmark: Postmark;
}

/** A stamp's details: its art, its city, and the morning it arrived. */
export function PostmarkCard({ postmark }: Readonly<PostmarkCardProps>) {
  return (
    <div
      className={surfaceVariants({
        size: "sm",
        pad: "none",
        className: "flex items-center gap-3 p-2 pr-4 shadow-object",
      })}
    >
      <Image
        src={postmark.stamp_url}
        // served by this deployment's API, which the optimizer refuses on a private IP (self-host, local)
        unoptimized
        alt={`${postmark.city} stamp`}
        width={44}
        height={56}
        className="h-14 w-11 shrink-0 object-contain"
      />
      <div className="flex min-w-0 flex-col">
        <p className="truncate text-sm font-medium text-ink">{postmark.city}</p>
        <p className="truncate text-xs text-ink-muted">{postmark.country}</p>
        <p className="mt-1 text-xs text-ink-faint tabular-nums">
          {formatDate(parseISO(postmark.card.date), "long", {
            locale: FIXED_LOCALE,
          })}
        </p>
      </div>
    </div>
  );
}
