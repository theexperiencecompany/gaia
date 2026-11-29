"use client";

import { Chip } from "@heroui/react";
import { Globe02Icon } from "@icons";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import type { HttpRequestDescription } from "./bashCommand";

const TILE_ICON_SIZE_PX = 21;
const GLOBE_TILE = "bg-zinc-700";

const METHOD_TONE: Record<string, string> = {
  GET: "bg-emerald-400/10 text-emerald-400",
  POST: "bg-blue-400/10 text-blue-400",
  PUT: "bg-amber-400/10 text-amber-400",
  PATCH: "bg-amber-400/10 text-amber-400",
  DELETE: "bg-red-400/10 text-red-400",
};
const OTHER_METHOD_TONE = "bg-zinc-700/50 text-zinc-400";

/** The favicon of a host through the same Google service integration logos use. */
function hostFaviconUrl(host: string): string {
  return `https://www.google.com/s2/favicons?domain=${host}&sz=64`;
}

/** The tile of an HTTP request: the target host's favicon, or a globe when the host is unknown. */
export function HttpRequestTile({
  http,
}: Readonly<{ http: HttpRequestDescription }>) {
  if (!http.host) {
    return (
      <div className="relative rounded-lg p-1">
        <div className={`absolute inset-0 rounded-lg ${GLOBE_TILE}`} />
        <Globe02Icon
          width={TILE_ICON_SIZE_PX}
          height={TILE_ICON_SIZE_PX}
          className="relative text-zinc-300"
        />
      </div>
    );
  }
  return (
    <IntegrationIcon
      integrationId={http.host}
      iconUrl={hostFaviconUrl(http.host)}
      size={TILE_ICON_SIZE_PX}
      showBackground
    />
  );
}

/** A small badge with the request's method, toned by what the method does. */
export function HttpMethodChip({ method }: Readonly<{ method: string }>) {
  return (
    <Chip
      size="sm"
      variant="soft"
      className={`h-5 shrink-0 text-[10px] font-medium ${METHOD_TONE[method] ?? OTHER_METHOD_TONE}`}
    >
      {method}
    </Chip>
  );
}
