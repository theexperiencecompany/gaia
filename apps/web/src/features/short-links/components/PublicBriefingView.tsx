"use client";

import { useEffect } from "react";
import { sanitizeRedirectUrl } from "@/lib/url-safety";

import type { LinkViewProps } from "../types";

/**
 * A shared brief's front page: its kicker, date and headline, never its items or edition.
 * Its owner is sent on to the full brief, which only they get a URL for.
 */
export function PublicBriefingView({
  view,
}: Readonly<LinkViewProps<"briefing">>) {
  const fullUrl = view.full_url;

  useEffect(() => {
    const safeUrl = fullUrl && sanitizeRedirectUrl(fullUrl);
    if (safeUrl) window.location.replace(safeUrl);
  }, [fullUrl]);

  return (
    <article className="flex flex-col gap-2">
      <p className="flex items-center gap-2 text-xs tracking-wide text-ink-faint uppercase">
        {view.kicker}
        <span aria-hidden className="size-0.5 rounded-full bg-ink-ghost" />
        {view.date}
      </p>
      <h1 className="text-2xl font-medium text-pretty text-ink-strong">
        {view.headline}
      </h1>
    </article>
  );
}
