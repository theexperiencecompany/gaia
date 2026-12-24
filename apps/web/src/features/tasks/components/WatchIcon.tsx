"use client";

import { AiWebBrowsingIcon } from "@icons";

import { AppIcon } from "@/features/tasks/components/AppIcon";
import type { WatchSource } from "@/features/tasks/model/taskModel.types";

/** What a watch reads, by its mark: the app's logo, the site's icon, or the web when it has no one source. */
export function WatchIcon({
  source,
  size = 16,
}: {
  source: WatchSource;
  size?: number;
}) {
  if (source.integration_id || source.site) {
    return (
      <AppIcon
        id={source.integration_id ?? undefined}
        site={source.site ?? undefined}
        size={size}
      />
    );
  }
  return <AiWebBrowsingIcon size={size} className="shrink-0 text-ink-muted" />;
}
